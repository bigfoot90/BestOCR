# BestOCR

Local web application that turns PNG, JPG and PDF scans without text into editable documents. It runs on CPU, in Docker containers, with the models served by Docker Model Runner (DMR).

The interface is in Italian for now. All its texts are in one file, so [translations](#contributing) are easy to add.

## Getting started

You need Docker Engine with the Compose plugin, about 20 GB of free disk space and the Model Runner plugin. On Ubuntu and Debian:

```bash
sudo apt-get update && sudo apt-get install docker-model-plugin
docker model version
```

From the project folder:

```bash
docker compose up -d --build
docker model pull hf.co/PaddlePaddle/PaddleOCR-VL-1.8-GGUF
docker model pull ai/qwen3-vl:2B-UD-Q4_K_XL
docker model pull hf.co/mradermacher/Jev-Vision-2B-GGUF:Q4_K_M
```

Open <http://localhost:8080>, choose model, layout, language and DPI and drop a document: the recognition starts at once. Models can also be downloaded from the interface.

On first use the app downloads the layout detector (about 135 MB) and the `structure` container downloads the PP-StructureV3 models. After that the network is no longer needed.

The app only answers to the computer it runs on. To open it from another computer on the network, copy `.env.example` to `.env`, set `BIND=0.0.0.0` and restart. The app has no password: whoever reaches the port sees every document.

## Interface

The document takes all the space left by thin bars, and the window itself never scrolls.

- **One document at a time**: settings are chosen on the start screen, before the file. **Nuova scansione** (new scan) goes back there, after asking if something is still running. Reloading the page returns to the document on screen.
- **Settings and metrics** are in a panel on the left, opened and closed with **Impostazioni** at the bottom left. Beside a document the settings only tell how it was read. It starts open from 1200 px wide and closed below. From 900 px it sits beside the document and your choice is remembered; below, it opens over the document.
- **Side by side**, every block of the result is at the height it has in the original, and the two pages scroll together.
- **Confronto modelli** (model comparison): choose the models and press **Elabora** to run the ones without a result, one after the other, with the same DPI, layout and language and without descriptions. The tab shows the metrics and the rebuilt pages next to the original. **Usa questo risultato** opens one of them in the other tabs, where it can be downloaded.
- **Boxes** have a colour for each kind of content: titles, columns, text, tables, images, charts, captions, formulas, signatures and stamps, headers and footers, page numbers. The legend under the document shows and hides them.
- **On wide windows** a finished result opens next to the original. **On small ones**, tools that do not fit in the toolbar move to the **⋮** menu.
- **Right click** on a box to copy its text, save its crop, see its details or filter by type. Right click elsewhere on the page for zoom, pages, boxes and downloads. Shift + right click, or a text selection, keeps the browser menu.
- **Keyboard**: ← and → change page, + and − zoom, 0 returns to automatic zoom, Esc closes. Ctrl + wheel zooms too.

## Models

| Model | Engine | Origin |
|---|---|---|
| PaddleOCR-VL 1.8 (default) | DMR | official PaddlePaddle GGUF |
| PP-StructureV3 | `structure` container, PaddlePaddle | PaddleOCR 3.8 |
| Xiaomi-OCR-0 | DMR | third-party GGUF, not verified by Xiaomi |
| GLM-OCR | DMR | Docker `ai/` catalog |
| MiniCPM-OCR 1.0 | DMR | official OpenBMB GGUF |
| Qwen3-VL 2B | DMR | descriptions only |
| Jev-Vision 2B | DMR | captions only, plus similarity if enabled; third-party GGUF |

To add or change a model, edit `app/bestocr/models.yaml` and rebuild the image.

## How it works

1. The page is converted to an image at the chosen DPI and deskewed (pypdfium2, OpenCV).
2. PP-DocLayoutV4 or V3, on onnxruntime, finds titles, text, tables, images, charts, formulas and stamps. If it cannot be downloaded, a less accurate fallback model included in the image is used, and the app says so.
3. Each box is cropped and sent to the chosen model with the official prompt for its type. PP-StructureV3 is the exception: it analyses the whole page with its own layout.
4. PP-OCRv6 small, on onnxruntime, measures lines and font sizes. If the chosen model fails on a text, the block uses this reading and declares it.
5. The formatting inside the text is measured on the scan, because the models return only the words (see [Formatting](#formatting)).
6. The rebuilt page is compared with the original (see [Verification](#verification)).
7. Qwen3-VL describes images, charts, signatures and stamps. Formulas and tables are described only if their transcription failed or is incomplete, because otherwise their content is already in the document. Images and charts that already have their own caption are skipped (see [Captions](#captions)). The same model is used whatever OCR model is chosen.

Descriptions come last because they can take long. Each page can be looked at as soon as it is read: where a description is on its way there is a loader, replaced when the text arrives. Downloads are enabled when everything is finished. Stopping during this last step keeps the document, with the descriptions made so far.

So onnxruntime and OpenCV work around the OCR models, not in their place.

## Formatting

The words come from the chosen model; how they look is measured on the page, so it does not change with the model.

- **Bold and italic** are decided word by word, comparing stroke width and slant with the same word set in type.
- **Paragraphs**: a line ends a paragraph if the first word of the next one would have fitted on it. Alignment (left, centred, right, justified) and indents come from the position of the lines.
- **Lists**: bullets, numbers, letters and Roman numerals, with their levels. In Word they are native lists: adding an item renumbers the others. Markdown only has bullets and numbers, so letters and Roman numerals are written after a bullet.

Underlined and struck-through text is not recognised, nor is bold inside table cells. At 100 DPI strokes are about one pixel wide: grey or coloured bold text can come out regular.

## Layout and formulas

- **PP-DocLayoutV4** (default): the one PaddleOCR pairs with PaddleOCR-VL 1.8.
- **PP-DocLayoutV3**: the previous version.

Both locate formulas, and the chosen OCR model transcribes them to LaTeX. If the transcription fails or is incomplete, the formula stays in the document as an image. PP-StructureV3 reads formulas too, because here it uses the PaddlePaddle engine: its documentation asks to disable them only with the onnxruntime engine.

## Captions

Before describing an image or a chart, the app looks for its caption among the text boxes:

1. A position rule solves the obvious cases: a box classified as a caption, or a label such as "Figure 1", close and aligned.
2. In the other cases **Jev-Vision 2B**, a decision model, decides. It sees the figure and the nearby texts, numbered, and says which one is the caption, or none. It takes about 4 seconds per figure on 4 cores.

If there is a caption, no description is generated. A bare label such as "Figure 1" is not enough. The chosen box and the confidence of the model are shown in the details of the figure.

If Jev-Vision has not been downloaded only the rule is used, and the app says so. Its licence is stated as "mixed-source-research": the authors release it for research and ask users to check the terms before any commercial use. As an alternative set `DECISION_MODEL=ai/qwen3-vl:2B-UD-Q4_K_XL`, slightly less accurate but already downloaded for the descriptions.

### Decision models and Docker Model Runner

llama.cpp serves decision models on a dedicated endpoint, `/v1/systemone`. DMR does not forward it: version 1.2.11 answers 404, and the route is not in the code as of 23 December 2026. For this reason the app queries Jev-Vision through the chat endpoint and reads the probability of each answer. Models that require that endpoint cannot be used, such as MiniCPM-OCR Jev, which compares scan, text and rebuilt page.

To follow:

- [docker/model-runner #1076, *Decision Models Support*](https://github.com/docker/model-runner/issues/1076): the request for DMR. It was closed as completed on 1 October 2026, but with no linked PR and without the endpoint in the code.
- [ggml-org/llama.cpp #29818](https://github.com/ggml-org/llama.cpp/pull/29818): the PR that brought the endpoint to llama.cpp, merged on 2 October 2026.

To check whether it has arrived after a DMR update: `curl -i -X POST http://localhost:12434/engines/llama.cpp/v1/systemone`. As long as it answers 404, it is not there.

## Model context in DMR

DMR gives each model a context of 4096 tokens, too few for tables and dense pages. The app sets the right value by itself, right before each run, with a call to `POST /engines/_configure`:

| Model | Context | Source of the value |
|---|---|---|
| PaddleOCR-VL 1.8 | 16384 | official guide |
| MiniCPM-OCR 1.0 | 8192 | official guide |
| GLM-OCR | 8192 | our choice |
| Xiaomi-OCR-0 | 8192 | our choice: the guide uses 16384 with vLLM for whole pages, here crops are sent |
| Qwen3-VL 2B | 8192 | our choice |
| Jev-Vision 2B | 8192 | our choice |

To change it, edit `context` in `app/bestocr/models.yaml` and rebuild the image. A larger context uses more RAM.

To set it by hand, for example when using the model outside the app:

```bash
docker model configure --context-size 16384 hf.co/PaddlePaddle/PaddleOCR-VL-1.8-GGUF
```

If DMR refuses the automatic call, the app goes on and shows a warning with the command to use.

## Verification

The main risk is losing a piece of the document. At the end of a run the app compares two images of the whole page: the deskewed original and the rebuilt page, rendered as in the PDF you download. Nothing is read again.

1. Descriptions and data extracted from charts are removed from the compared copy, because they are not in the original. They stay in the downloaded files.
2. Outside the boxes, any group of ink in the original is a missing piece. Specks, lone lines and page frames are ignored.
3. For each box, the amount of ink in the original is compared with the ink of the same block in the rebuilt page. Position does not matter, because a paragraph may wrap differently.

The **Verifica** tab shows the missing pieces, cut out from the original and numbered on it, then the two pages side by side or overlaid. The type buttons leave some boxes out: after choosing, press **Ricalcola con questi riquadri** (recompute).

- **Content found**: share of the original ink that is also in the rebuilt page.
- **Missing pieces**: how many parts of the original are absent, wholly or in part.
- **Similar layout**: how much the ink falls in the same areas of the sheet, with a tolerance of about 2.5 mm on an A4.
- **CER and WER**: percentage of wrong characters (*Character Error Rate*) and words (*Word Error Rate*). They are the real error, computed only if you paste the correct text.

A box is reported when it has lost about 15-20% of its text (25% if it has up to three lines), 35% of a table, or 60% of a formula or picture. Smaller losses, such as a few words in a paragraph or one row of a large table, are not seen. The comparison does not say whether the words are right: for that see `ocr` below.

### Checking the words too

`SIMILARITY_METHOD` adds a second check to the comparison described above:

- `image` (default): no other check.
- `ocr`: PP-OCRv6 also reads both images, and the two readings are compared character by character. It finds misread words. If the reader misreads the original it can report a difference that does not exist, and if the model and the reader make the same mistake the difference is not seen: this is more likely with PP-StructureV3, which belongs to the same family.
- `jev`: the decision model looks at each text box in the original and in the result and says whether the text is the same. The interface shows one more metric and, in the **Verifica** tab, the list of boxes to check.

Measured on 54 pairs of boxes, in Italian and Polish, 36 of them altered on purpose (one character changed or one word removed):

| | Alterations found | Time |
|---|---|---|
| `ocr` | 36 of 36 | about 4 seconds per page |
| `jev` (Jev-Vision 2B) | 32 of 36 | about 5 seconds per box |

JEV did not flag any of the 18 unaltered boxes. It says whether a box differs, not where, so it is a second opinion and not a replacement. Asking about a whole page at once does not work: at that scale letters are too small. The threshold was chosen on synthetic pages similar to these, so results on real documents may differ.

## Other metrics

- **Words as in the PDF**: comparison with the text already in the PDF, if any.
- **Generation speed**: measured by llama.cpp, without the time spent reading the image.
- **Layout confidence**: mean of the detector scores.

The first use of a model includes loading it into memory: to compare times, repeat the run.

## Settings

Copy `.env.example` to `.env`, change only what you need, then run `docker compose up -d`:

| Variable | Default | Use |
|---|---|---|
| `PORT` | `8080` | port of the app |
| `BIND` | `127.0.0.1` | address it listens on |
| `THREADS` | `4` | threads used by the models |
| `LAYOUT` | `v4` | initial layout, `v4` or `v3` |
| `DESCRIPTOR_MODEL` | Qwen3-VL 2B | another DMR vision model, for example `ai/qwen3-vl:4B-UD-Q4_K_XL` |
| `DECISION_MODEL` | Jev-Vision 2B | another model to recognise captions |
| `SIMILARITY_METHOD` | `image` | `ocr` or `jev` add a check on the words to the verification |
| `DMR_URL` | port 12434 of the host | address of Model Runner |
| `FORMULA_MODEL` | `PP-FormulaNet_plus-S` | formula model of PP-StructureV3 |

A variable with the same name already set in the shell wins over the `.env` file.

### DPI

The initial value is 150. Higher DPI help with small print. Scans are never enlarged, so the interface only shows the options that are useful for the uploaded file:

- **PNG and JPG**: the resolution written in the file is used. If it is missing, or is a placeholder such as 72 or 96, it is estimated from an A4 sheet.
- **Scanned PDFs**: the image inside each page is measured, and the most detailed one counts.
- **PDFs with visible text or no large image**: all options stay, because they have no resolution of their own.

### Document language

It is chosen in the interface for each document: Italian (default) or Polish. It is passed to PP-StructureV3 and written in the DOCX, so that the spell checker uses the right language. DMR models recognise the language by themselves and have no such setting. For Italian and Polish PP-StructureV3 uses the same model for the Latin alphabet, so the reading does not change. Descriptions are always in Italian.

## Known limits

- Descriptions are generated and can contain errors, especially on charts and on the words of stamps: read them again.
- Signatures are recognised with rules on the ink, because the detector has no class for them. Signatures over text can be missed.
- DOCX, DOC and PDF keep columns, sizes, alignment, colours and proportions, but only use fonts compatible with Arial or Times. Descriptions make the document longer, so it can take more pages than the original.
- Columns nested in other columns are rebuilt one after the other.
- Pages rotated by 90 or 180 degrees are not turned automatically.

## Troubleshooting

- **Model Runner not connected**: check `curl http://localhost:12434/models`. If it answers there but not from the app, a firewall blocks the traffic from the Docker network to port 12434 of the host.
- **PP-StructureV3 not reachable**: `docker compose logs structure`.
- **Delete the documents and models of the app**: `docker compose down -v`.

## Tests

```bash
python -m venv .venv && . .venv/bin/activate
pip install -r app/requirements.txt pytest httpx2
pytest tests
```

They also need `pandoc`, LibreOffice Writer and the Liberation fonts. `tests/samples` holds two synthetic scans, in Italian: `report` with every type of element, `formatting.jpg` with bold, italic, alignments and nested lists.

## Contributing

Code, comments, API and documentation are in English.

| Path | Content |
|---|---|
| `app/bestocr/` | web API (`main.py`), run queue (`engine.py`), layout, reconstruction, exports, verification |
| `app/static/` | interface, plain JavaScript modules without a build step |
| `app/static/locales/` | texts shown to the user, one file per language |
| `structure/` | PP-StructureV3 service |

No sentence for the user is written in the code: the server sends message keys with their arguments, and the interface looks them up in the locale file. To translate the interface, copy `app/static/locales/it.json`, translate the values and set `LOCALE` in `app/bestocr/config.py`. The prompts in `engine.py` that generate the descriptions ask for Italian and must be changed separately. A language selector is planned.
