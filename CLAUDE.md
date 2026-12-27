@AGENTS.md

## Command output

- When you run `grep`, send the output to a file in the scratchpad directory (never inside the repo), then show only the lines that matter.
  Example: `grep -rn "pattern" src > "<scratchpad>/grep.txt"; wc -l < "<scratchpad>/grep.txt"; head -20 "<scratchpad>/grep.txt"`
- Do the same for any command that can print more than about 4 KB (logs, diffs, JSON, long files, test runs). Keep the full output, stderr included, in a scratchpad file, then print the count and the lines that answer the question. If you leave lines out, say how many and name the file.
- When the answer is a number or a short list, write a small script that reads the data and prints only the answer.
