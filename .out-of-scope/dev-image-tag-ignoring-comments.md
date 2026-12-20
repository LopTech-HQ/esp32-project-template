# Dev image tag that ignores comments

The dev image's tag stays a hash of the committed files in `.devcontainer/` (without `devcontainer.json`), byte
for byte. A tag that leaves comment lines out of that hash, so a comment-only Dockerfile edit would need no new
image, is not planned.

## Why this is out of scope

A comment-only edit to the image's inputs is rare, and it can wait for the next real image change, which
publishes a new image anyway (#147 does this for the script paths that #146 moved).

Leaving comments out is also not a simple rule. A few lines that start with `#` change the build: parser
directives such as `# syntax=` and `# escape=`, and every `#` line inside a heredoc, which is part of the file
the heredoc writes. The hash would have to parse the Dockerfile the way Docker does and keep doing so as the
Dockerfile grows. Today it hashes git's own entries for the files, which needs no parsing and cannot be wrong
about what changed.

## Prior requests

- #148: "Leave comment lines out of the dev image tag hash"
