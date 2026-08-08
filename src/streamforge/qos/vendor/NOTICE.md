# Vendored: hls.js

`hls.min.js` in this directory is `dist/hls.min.js` from the official
[hls.js](https://github.com/video-dev/hls.js) GitHub release
[v1.6.17](https://github.com/video-dev/hls.js/releases/tag/v1.6.17)
(`release.zip`), extracted and committed as-is -- unmodified upstream build
output, Apache-2.0 licensed.

Committed rather than fetched at test time so `qos/harness.py` and CI are
hermetic and offline-safe -- the same reasoning `tensorlower` uses for vendoring
`onnx.proto3`.

| Fact | Value |
|---|---|
| Version | v1.6.17 |
| Source | `https://github.com/video-dev/hls.js/releases/download/v1.6.17/release.zip` (`dist/hls.min.js`) |
| SHA-256 | `bf908f85f3941c514bd3df640695d1bf1190798720a74569700f64cc19845d6b` |
| License | Apache-2.0 |
