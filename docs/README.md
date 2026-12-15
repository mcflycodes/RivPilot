# Documentation and local preview

RivPilot's maintained guides are the [root README](../README.md),
[contribution guide](../CONTRIBUTING.md), [security policy](../SECURITY.md),
[settings reference](SETTINGS.md), [release procedure](RELEASING.md),
[SLA behavior guide](SPEED_LIMIT_ASSIST.md), [combined speed control](COMBINED_SPEED.md),
[driving profile speed offsets](PERSONALITY_SPEED_OFFSET.md), [lane changes](LANE_CHANGE.md)
and [lane-change replay](LANE_CHANGE_REPLAY.md).
Other Markdown pages in this directory carry an upstream-documentation notice.
Their support channels, roadmap, vehicle lists and policies belong to upstream,
not RivPilot. In particular, docs/AI_POLICY.md and docs/CONTRIBUTING.md do not
override the root contribution guide.

The local renderer (`serve.py`, `template.html` and assets) is inherited from
openpilot. Its navigation, glossary, branding and edit links still reference
upstream; they are not RivPilot contact channels. This repository does not publish
docs.comma.ai and has no automatic documentation publishing workflow.

For a local preview only, the inherited development commands are:

```bash
op docs --build
op docs
```

The second command runs the preview server until stopped. Previewing does not
publish the documentation or validate upstream instructions for this fork.
