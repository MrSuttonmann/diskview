"""Parallel disk scanner.

The tree is scanned in bounded *chunks*. A chunk starts from one or more
folders, walks depth first until it has seen about ``budget`` entries, and
returns compact per-folder records plus the folders it did not reach. Those
leftovers are batched into new chunks, so every worker stays busy and results
stream into the UI as they arrive.

Chunks run in a pool of worker processes. Threads would not help: the
per-file work holds CPython's GIL, so threads only queue up behind each other.
Processes give real parallelism on fast disks and keep many reads in flight on
slow ones (spinning disks, NFS/SMB, a cold cache). Without a pool, chunks run
in-process one after another.
"""

from __future__ import annotations

import heapq
import multiprocessing
import os
import signal
import stat
import threading
import time
from concurrent.futures import FIRST_COMPLETED, Executor, Future, ProcessPoolExecutor, wait

from .tree import Node

TOP_FILES_KEEP = 1000
"""How many of the largest files are remembered for the "largest files" view."""

CHUNK_ENTRIES = 20_000
"""Entries a worker scans before handing back the folders it hasn't visited."""

PRIORITY_ENTRIES = 5_000
"""Entries scanned at once when the user opens a folder the scan hasn't reached."""

DEFAULT_WORKERS = min(16, max(2, os.cpu_count() or 2))

# Shapes of the data passed between processes. Plain tuples pickle quickly.
Subdir = tuple[str, int, int, bool]  # name, disk, apparent, is another filesystem
HardLink = tuple[int, int, int, int]  # st_dev, st_ino, disk, apparent
Record = tuple[int, str, int, int, int, bool, int, list[Subdir], list[HardLink]]
"""One folder: root index, relative path, own disk, own apparent, files, error, error count,
subfolders, hard-linked files."""
TopFile = tuple[int, int, str]  # disk, apparent, path
ChunkResult = tuple[list[Record], list[tuple[int, str]], list[TopFile], int, int]
"""records, unvisited (root index, relative path) pairs, largest files, files seen, bytes seen."""
Batch = list[tuple[Node, str]]


def worker_init() -> None:
    """Set up a worker process: leave Ctrl-C to the UI and keep stray output off the screen."""
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    try:
        devnull = os.open(os.devnull, os.O_WRONLY)
        os.dup2(devnull, 1)
        os.dup2(devnull, 2)
    except OSError:
        pass


def make_pool(workers: int) -> Executor | None:
    """A process pool for scanning, or ``None`` for in-process scanning.

    Uses the ``forkserver`` start method so workers never inherit the UI's
    threads or terminal state.
    """
    if workers <= 1:
        return None
    try:
        ctx = multiprocessing.get_context("forkserver")
        return ProcessPoolExecutor(max_workers=workers, mp_context=ctx, initializer=worker_init)
    except (OSError, ValueError, ImportError):
        return None


def join(base: str, rel: str) -> str:
    """Join a relative path to a scan root, without doubling the slash when the root is ``/``."""
    if not rel:
        return base
    return base + rel if base.endswith(os.sep) else base + os.sep + rel


def scan_chunk(
    paths: list[str], one_fs: bool, dev: int | None, budget: int, min_top: int
) -> ChunkResult:
    """Scan from ``paths`` (depth first) until roughly ``budget`` entries have been seen.

    Records come out parents-first. Folders on a different device from ``dev``
    are reported but not entered when ``one_fs`` is set. Only regular files
    larger than ``min_top`` bytes are considered for the largest-files list.
    Runs in a worker process, so it must stay a plain top-level function.
    """
    records: list[Record] = []
    frontier: list[tuple[int, str]] = []
    top: list[TopFile] = []
    files = nbytes = seen = 0
    sep = os.sep
    is_dir, is_reg = stat.S_ISDIR, stat.S_ISREG
    stack = [(i, "") for i in range(len(paths))]
    while stack:
        root, rel = stack.pop()
        if seen >= budget:
            frontier.append((root, rel))
            continue
        full = join(paths[root], rel)
        own_d = own_a = own_f = errs = 0
        err = False
        subs: list[Subdir] = []
        links: list[HardLink] = []
        try:
            it = os.scandir(full)
        except OSError:
            records.append((root, rel, 0, 0, 0, True, 1, subs, links))
            continue
        with it:
            while True:
                try:
                    entry = next(it)
                except StopIteration:
                    break
                except OSError:
                    err = True
                    errs += 1
                    break
                try:
                    st = entry.stat(follow_symlinks=False)
                except OSError:
                    errs += 1
                    continue
                seen += 1
                mode = st.st_mode
                if is_dir(mode):
                    if one_fs and st.st_dev != dev:
                        subs.append((entry.name, 0, 0, True))
                    else:
                        subs.append((entry.name, st.st_blocks * 512, st.st_size, False))
                        stack.append((root, rel + sep + entry.name if rel else entry.name))
                    continue
                disk, app = st.st_blocks * 512, st.st_size
                own_d += disk
                own_a += app
                own_f += 1
                if st.st_nlink > 1:
                    links.append((st.st_dev, st.st_ino, disk, app))
                if disk > min_top and is_reg(mode):
                    item = (disk, app, entry.path)
                    if len(top) < TOP_FILES_KEEP:
                        heapq.heappush(top, item)
                    elif disk > top[0][0]:
                        heapq.heappushpop(top, item)
        records.append((root, rel, own_d, own_a, own_f, err, errs, subs, links))
        files += own_f
        nbytes += own_d
    return records, frontier, top, files, nbytes


class Scanner:
    """Scans the tree below ``root_path`` in the background and keeps the totals.

    Call :meth:`start`, then read ``root`` (a :class:`~diskview.tree.Node`) and
    the progress counters at any time from another thread.

    Hard-linked files are counted once. With ``one_fs`` (the default) other
    filesystems mounted inside the tree are listed but not entered, like
    ``du -x``.
    """

    def __init__(
        self,
        root_path: str,
        one_fs: bool = True,
        pool: Executor | None = None,
        workers: int = 1,
        chunk_entries: int = CHUNK_ENTRIES,
    ) -> None:
        self.root_path = root_path
        self.one_fs = one_fs
        self.pool = pool
        self.workers = workers if pool else 1
        self.chunk_entries = chunk_entries
        self.root = Node(root_path, None)
        self.root.pending = 1
        self.files = 0
        self.bytes = 0
        self.errors = 0
        self.cancelled = False
        self.finished = False
        self.started_at = time.time()
        self.elapsed = 0.0
        self.top: list[TopFile] = []  # min-heap of the largest files
        self._top_paths: set[str] = set()
        self._inodes: set[tuple[int, int]] = set()
        self._futures: dict[Future[ChunkResult], Batch] = {}
        self._local: list[Batch] = []
        self._lock = threading.Lock()  # _apply runs on the collector and on-demand threads
        self._done = threading.Event()
        self.dev: int | None
        try:
            st = os.lstat(root_path)
        except OSError:
            self.dev = None
        else:
            self.dev = st.st_dev
            self.root.own_disk = st.st_blocks * 512
            self.root.own_app = st.st_size

    # ---- public API

    def start(self) -> None:
        """Begin scanning on a background thread."""
        self.started_at = time.time()
        threading.Thread(target=self._run, name="diskview-scanner", daemon=True).start()

    def cancel(self) -> None:
        """Stop scanning as soon as possible. Results already applied stay."""
        self.cancelled = True
        for future in list(self._futures):
            future.cancel()  # queued chunks; ones already running finish on their own

    def wait(self, timeout: float | None = None) -> bool:
        """Block until the scan finishes. Returns False if ``timeout`` expired first."""
        return self._done.wait(timeout)

    def prioritize(self, node: Node) -> None:
        """Scan ``node`` now, on the caller's thread, because the user just opened it.

        Whichever scan of a folder finishes first wins; the other one's results
        for that folder and everything below it are ignored, so nothing is
        counted twice.
        """
        if self.finished or self.cancelled or node.listed or node.mount:
            return
        path = node.path()
        result = scan_chunk([path], self.one_fs, self.dev, PRIORITY_ENTRIES, 0)
        with self._lock:
            if not self.cancelled:
                self._apply([(node, path)], result)

    def find(self, path: str) -> Node | None:
        """The node for ``path`` (absolute, inside this scan), if it has been found yet."""
        rel = os.path.relpath(path, self.root_path)
        node: Node | None = self.root
        if rel == ".":
            return node
        for part in rel.split(os.sep):
            node = node.child(part) if node else None
        return node

    def top_files_under(self, folder: str, apparent: bool = False) -> list[TopFile]:
        """The largest files below ``folder`` that the scan has seen, biggest first."""
        prefix = folder if folder.endswith(os.sep) else folder + os.sep
        items = [t for t in list(self.top) if t[2].startswith(prefix)]
        items.sort(key=lambda t: t[1] if apparent else t[0], reverse=True)
        return items

    def remove(self, parent: Node, name: str, disk: int = 0, app: int = 0) -> int:
        """Update the totals after ``name`` inside ``parent`` was deleted from disk.

        For a folder the sizes come from the tree; for a file pass its ``disk``
        and ``app`` sizes. Returns the number of bytes freed on disk.
        """
        child = parent.child(name)
        if child is not None and not child.mount:
            parent.children.remove(child)
            d, a, i = child.totals()
            i += 1
        else:
            parent.own_disk -= disk
            parent.own_app -= app
            parent.own_files -= 1
            d, a, i = disk, app, 1
        for node in parent.ancestors():
            if node.done:
                node.disk -= d
                node.app -= a
                node.items -= i
        path = os.path.join(parent.path(), name)
        prefix = path + os.sep
        with self._lock:
            self.top = [t for t in self.top if t[2] != path and not t[2].startswith(prefix)]
            heapq.heapify(self.top)
            self._top_paths = {t[2] for t in self.top}
        return d

    # ---- internals

    def _args(self, batch: Batch) -> tuple[list[str], bool, int | None, int, int]:
        min_top = self.top[0][0] if len(self.top) >= TOP_FILES_KEEP else 0
        return [p for _, p in batch], self.one_fs, self.dev, self.chunk_entries, min_top

    def _submit(self, batch: Batch) -> None:
        """Queue a batch of (node, path) folders; many small folders travel as one task."""
        if self.pool is not None:
            try:
                future = self.pool.submit(scan_chunk, *self._args(batch))
            except Exception:  # pool unusable (e.g. shut down): carry on in this process
                self.pool = None
                self.workers = 1
            else:
                self._futures[future] = batch
                return
        self._local.append(batch)

    def _run(self) -> None:
        try:
            with self._lock:
                self._submit([(self.root, self.root_path)])
            while not self.cancelled:
                with self._lock:
                    futures = list(self._futures)
                    batch = self._local.pop() if not futures and self._local else None
                    if not futures and batch is None:
                        break
                if batch is not None:
                    result = scan_chunk(*self._args(batch))
                    with self._lock:
                        self._apply(batch, result)
                    continue
                # The timeout lets us notice tasks added by on-demand scans.
                done, _ = wait(futures, timeout=0.25, return_when=FIRST_COMPLETED)
                for future in done:
                    if self.cancelled:
                        return
                    with self._lock:
                        batch = self._futures.pop(future)
                    try:
                        result = future.result()
                    except Exception:  # e.g. a worker was killed: redo the work here
                        self.pool = None
                        self.workers = 1
                        result = scan_chunk(*self._args(batch))
                    with self._lock:
                        if not self.cancelled:
                            self._apply(batch, result)
        finally:
            self.elapsed = time.time() - self.started_at
            self.finished = True
            self._done.set()

    def _apply(self, batch: Batch, result: ChunkResult) -> None:
        """Graft a chunk's results into the tree. Caller holds ``self._lock``."""
        records, frontier, top, _, _ = result
        files = nbytes = 0
        sep = os.sep
        nodes = {(i, ""): node for i, (node, _) in enumerate(batch)}
        for root, rel, own_d, own_a, own_f, err, errs, subs, links in records:
            node = nodes.get((root, rel))
            if node is None or node.listed:
                continue  # already scanned on demand: skip it and everything below it
            node.listed = True
            for st_dev, st_ino, d, a in links:  # count hard-linked files once
                key = (st_dev, st_ino)
                if key in self._inodes:
                    own_d -= d
                    own_a -= a
                else:
                    self._inodes.add(key)
            node.own_disk += own_d
            node.own_app += own_a
            node.own_files = own_f
            node.error = err
            self.errors += errs
            files += own_f
            nbytes += own_d
            pending = 0
            for name, d, a, is_mount in subs:
                child = Node(name, node)
                if is_mount:
                    child.mount = True
                    child.done = True
                else:
                    child.own_disk, child.own_app, child.pending = d, a, 1
                    nodes[(root, rel + sep + name if rel else name)] = child
                    pending += 1
                node.children.append(child)
            node.pending += pending
            self._release(node)
        self.files += files
        self.bytes += nbytes
        self._merge_top(top)
        todo: Batch = []
        for root, rel in frontier:
            node = nodes.get((root, rel))
            if node is not None and not node.listed:
                todo.append((node, join(batch[root][1], rel)))
        # Split the leftovers into a couple of tasks per worker so they all stay busy.
        n = min(len(todo), self.workers * 2)
        for k in range(n):
            self._submit(todo[k::n])

    def _merge_top(self, items: list[TopFile]) -> None:
        for item in items:  # a file can arrive twice if two scans raced over its folder
            if item[2] in self._top_paths:
                continue
            if len(self.top) < TOP_FILES_KEEP:
                heapq.heappush(self.top, item)
                self._top_paths.add(item[2])
            elif item[0] > self.top[0][0]:
                self._top_paths.discard(heapq.heappushpop(self.top, item)[2])
                self._top_paths.add(item[2])

    def _release(self, node: Node | None) -> None:
        """One unit of work on ``node`` is done; finish it, and its parents, when none is left."""
        while node is not None:
            node.pending -= 1
            if node.pending > 0:
                return
            d, a, i = node.own_disk, node.own_app, node.own_files
            for c in node.children:
                d, a, i = d + c.disk, a + c.app, i + c.items + 1
            node.disk, node.app, node.items = d, a, i
            node.done = True  # last, so readers never see half-finished totals
            node = node.parent
