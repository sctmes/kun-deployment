# KUN deployment

This repository owns site inventory, assembly, offline installation, Release assets, and the public operator guide.

- Before changing site installation or recovery guidance, start at the [technical maintenance index](README.md#operations). The KUN deployment architecture owns runtime commands and recovery rules; link to it rather than copying the runbook. The public guide must remain usable without access to the private KUN repository.
- Keep field steps separate from maintainer actions. Distinguish an original node returning, a blank replacement, a manual takeover, and an explicitly authorized full-site reset. Do not infer production authorization from a documented command.
