# AI Policy

AI-assisted contributions are accepted only if:

- The PR follows the same rules as a non-AI PRs.
- It clearly states that it is AI-assisted and names the tool used.
- `AI-Assisted` label is added to PR the PR. If you can't do this, please ask a maintainer to add the label for you.
- It links to an issue not assigned to anyone else prior.
- AI-generated descriptions/comments are clearly marked and only used when
  required.
- A human drove the tool, reviewed every line, and can explain the change.
- It was not opened by a fully autonomous agent.
- You respond to review comments yourself.

This applies to issues, comments, pull requests, and suggested changes from
AI code review. Using AI for translation or grammar help is fine. AI output
may infringe copyright; it is your responsibility to make sure it does not.

The use of non-AI tools such as those for formatting, linting, and static
analysis are not covered by this policy.

You don't need to use the `AI-Assisted` label if you only used AI to learn about the codebase to help you contribute directly yourself. We trust you to follow this policy and label your work honestly. 

Unsolicited, undisclosed, or low-effort AI PRs will be closed.

Only humans can be named as co-authors, and AI can **never** sign off on a
commit. The Linux kernel trailer should be used to credit AI assistance, like
this:

```text
Assisted-by: <harness>:<model>
```