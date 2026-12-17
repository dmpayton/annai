# Blurred fields

The base file (`base.yaml`) blurs the sync key (`blur: [".api-key"]`); this scenario adds
the assignee names in the task list. The two lists are combined, and the
blur is applied in the page before anything is filmed.

<video controls muted playsinline preload="metadata" width="100%" src="../../assets/video/blur.mp4"></video>

```yaml
# examples/demo/blur.yaml
# Blur: base.yaml blurs ".api-key"; this scenario adds the assignee names.
title: Blurred fields
extends: base.yaml               # base.yaml sets blur: [".api-key"]
viewport: 1280x720
output:
  scale: 2                       # film at 2x so the 1080p canvas stays sharp
  size: 1080p                    # build a 1920x1080 canvas
blur: [".task-list .who"]       # added to the base's list

scenes:
  secrets:
    start: /index.html
    steps:
      - highlight: ".api-key"
        caption: "The sync key is blurred in the page, before a frame is filmed."
        hold: 3s
      - highlight: { css: ".task-list li .who", nth: 0 }
        caption: "This scenario also blurs who each task is assigned to."
        hold: 3s
```

What it shows:

- **Base and scenario `blur:` together**: the base file's `.api-key` and the
  scenario's `.task-list .who` are both blurred.
- **Overlay over blurred elements**: the highlight ring and captions are
  composited at build, so they are sharp even around blurred content.

See [Blur and privacy](../guides/blur-and-privacy.md) for what is and is not
blurred.
