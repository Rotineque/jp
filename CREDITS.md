# Credits

## Yogurt (JP Notes)

JP Notes, the recorder and note-taker that comes with JP, is a modified version of [Yogurt](https://github.com/FrigadeHQ/yogurt).

> MIT License. Copyright (c) 2026 Frigade

The full licence text is installed with JP in `notes\licenses\YOGURT-MIT.txt`, next to the notices for everything Yogurt itself includes: whisper.cpp and ggml, Silero VAD, sherpa-onnx, ONNX Runtime, libopus, Electron and others. "Yogurt" is Frigade's name for their app. We renamed ours so nobody mistakes it for theirs.

`installer/yogurt.patch` applies to Yogurt 0.3.113 and is also under the MIT licence.

## Models JP Notes downloads

JP does not ship these. JP Notes downloads them on first use from their publishers' pages, and each keeps its own terms.

| Model | By | Licence |
|---|---|---|
| [Parakeet TDT 0.6B v3](https://huggingface.co/nvidia/parakeet-tdt-0.6b-v3), speech to text ([converted to GGML and quantized](https://huggingface.co/ggml-org/parakeet-GGUF)) | NVIDIA | [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) |
| [TitaNet Large](https://huggingface.co/nvidia/speakerverification_en_titanet_large), telling speakers apart (converted to ONNX by sherpa-onnx) | NVIDIA | [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) |
| Whisper, speech to text | OpenAI | MIT |
| Silero VAD, voice detection | Silero Team | MIT |
| Gemma 4, Qwen3, gpt-oss, writing the notes | Google, Alibaba Cloud, OpenAI | Apache-2.0 |
| EmbeddingGemma 300M, search | Google | [Gemma Terms of Use](https://ai.google.dev/gemma/terms) |

## JP

- [rac](https://github.com/jamesbiederbeck/rac) by Victor Biederbeck (MIT): the CV data model
- [pywebview](https://pywebview.flowrl.com) (BSD), [Playwright](https://playwright.dev) (Apache-2.0), [pypdfium2](https://github.com/pypdfium2-team/pypdfium2) (Apache-2.0/BSD) with PDFium, [Beautiful Soup](https://www.crummy.com/software/BeautifulSoup/) (MIT), [markdownify](https://github.com/matthewwithanm/python-markdownify) (MIT), [pydantic](https://pydantic.dev) (MIT) and the [Anthropic SDK](https://github.com/anthropics/anthropic-sdk-python)

Every Python package in the installer is listed with its licence text in `licenses\THIRD_PARTY_PYTHON.txt`, where JP is installed.
