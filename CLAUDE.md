@AGENTS.md

## Command output

- When you run `grep`, send the output to a file in the scratchpad directory (never inside the repo), then show only the lines that matter.
  Example: `grep -rn "pattern" src > "<scratchpad>/grep.txt"; wc -l < "<scratchpad>/grep.txt"; head -20 "<scratchpad>/grep.txt"`
