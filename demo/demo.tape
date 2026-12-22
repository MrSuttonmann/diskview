# Renders docs/demo.gif with vhs (https://github.com/charmbracelet/vhs).
# Run by .github/workflows/demo.yml, after demo/make-tree.sh has built ~/demo.
Output docs/demo.gif

Set Shell "bash"
Set FontSize 16
Set Width 1100
Set Height 600
Set Padding 16
Set Theme "Dracula"
Set TypingSpeed 60ms
Env LANG "C.UTF-8"

Hide
Type "cd ~ && clear"
Enter
Show

# The filesystems overview
Type "diskview"
Sleep 400ms
Enter
Sleep 2.5s
Type "q"
Sleep 500ms

# Scan a folder and look around
Type "diskview demo"
Sleep 400ms
Enter
Sleep 2.5s
Enter
Sleep 1.8s
Backspace
Sleep 800ms
Type "jj"
Sleep 600ms
Enter
Sleep 1.5s
Backspace
Sleep 800ms

# Sort by name, by item count, then back to size
Type "s"
Sleep 1.2s
Type "s"
Sleep 1.2s
Type "s"
Sleep 1s

# Largest files anywhere below this folder
Type "t"
Sleep 2.5s
Backspace
Sleep 1s

# Help
Type "?"
Sleep 2.5s
Type "?"
Sleep 800ms
Type "q"
Sleep 500ms
