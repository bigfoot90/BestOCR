[Documentation](README.md)

# How it works

## The containers

```mermaid
flowchart LR
  B[Browser] --> A
  subgraph Computer
    A["app<br>web interface, API, queue<br>layout model and PP-OCRv6 on onnxruntime"]
    A -->|images of the boxes| D["Docker Model Runner<br>OCR, captions"]
    A -->|pictures| Q["llama-cpu<br>llama.cpp for Qwen3-VL"]
    A -->|page and boxes| S["structure<br>PP-StructureV3 on PaddlePaddle"]
    A -->|original, text, copy| J["jev<br>llama.cpp for MiniCPM-OCR Jev"]
  end
  A -.->|only if you write its address| R[Another server]
```

| Service | Job | Memory |
|---|---|---|
| `app` | interface, API, preparation of the pages, boxes, exports, verification | 0.8-1.4 GB, also with a hundred pages |
| Docker Model Runner | the vision models. It is a service of Docker, not a container of `compose.yaml` | about 2.5 GB for the model that reads, and as much for the one that helps |
| `structure` | PP-StructureV3 | under 100 MB until it is used, 2.5 GB with the models loaded, up to 5 GB while it reads a page with many [formulas](models.md#formula-models), and 0.7 GB after ten minutes without work |
| [`llama-cpu`](configuration.md#the-container-llama-cpu) | Qwen3-VL, and the models you write with its address, on the processor only | under 100 MB until it is used, about 3 GB while Qwen3-VL 2B works |
| `jev` | MiniCPM-OCR Jev, and the models you [write with its address](configuration.md#where-the-models-run) | under 100 MB until it is used, about 3 GB while it works |

## The path of a page

In the faithful mode:

1. The page is converted to an image at the chosen DPI and put on the sheet (see [Page preparation](#page-preparation)).
2. PP-DocLayoutV4, or the layout model you chose (see [Layout models](models.md#layout-models)), on onnxruntime, finds titles, text, tables, images, charts, formulas and stamps. The interface waits for its download. A program that uses the API without it gets a less accurate fallback model, included in the image, and a warning.
3. PP-OCRv6 small, on onnxruntime, measures lines and font sizes. Lines that no box contains get their own box.
4. You check the boxes and confirm them. From here on their position and type do not change, whatever model reads them.
5. Each box is cropped and sent to the chosen model with the official prompt for its type. PP-StructureV3 receives the page together with the boxes, and its own layout model is not used. PP-OCRv6 has already read the lines at point 3: if you choose it, they become the text of the boxes, and tables and formulas are sent to [another model](models.md#tables-and-formulas-by-another-model) if you want. What a model does not read stays a picture in the document and is reported, and no other model reads it in its place. If the server refuses the first three boxes, the reading stops and says why. Charts stay pictures: some models can turn them into a table, but its numbers would be guessed from the bars. A box with nothing but paper is not sent, because a model can write something even about that.
6. The formatting inside the text is measured on the scan, because the models return only the words (see [Formatting](#formatting)). The document can now be downloaded.
7. The rebuilt page is compared with the original (see [Verification](verification.md#verification)).
8. If requested, Qwen3-VL or the model you chose describes images, charts, signatures and stamps. Formulas and tables are described only if their transcription failed or is incomplete, because otherwise their content is already in the document. Images and charts that already have their own caption are skipped (see [Captions](descriptions.md#captions)). The same model describes them whatever model reads the text, so a picture has the same description in every version of the document. Only a formula or a table that one model could not read has a description just there.

Descriptions come last because they can take long. Where one is on its way there is a loader, replaced when the text arrives. A file downloaded meanwhile holds the descriptions ready at that moment. Stopping during the last two points keeps the document.

So onnxruntime and OpenCV work around the OCR models, not in their place.

## Page preparation

- **Trimming**: if the scan also shows what is around the sheet, such as the dark bed of the scanner, the sheet is cut out. If its outline is not clear nothing is cut.
- **Orientation**: pages turned by 90, 180 or 270 degrees are put upright, by reading a few lines in both directions. A page with almost no text stays as it is.
- **Deskewing**: small tilts are corrected.
- **Sheet size**: A4 (default), A3, A5, Letter, Legal or any size in millimetres. It gives the downloaded document its page size, and the scale of the fonts when the file does not say its resolution. Portrait or landscape is recognised by itself. If the page has other proportions, the missing part is filled with the colour of the paper.

The page is prepared once, and every following step uses the same image.

## Formatting

The words come from the chosen model; how they look is measured on the page, so it does not change with the model.

- **Bold and italic**: each word is compared with the same word set in type, for its slant and for the ink it has. Worn or blurred scans make every stroke thicker, and a page can be mostly in bold, so the regular and the bold weight are looked for together, among all the words of the page. A short word differs from its neighbours only if the measure is clear. A photocopy can be darker in some areas than in others: how much the ink varies is estimated too, and where it varies a lot the width of the words counts as well, because bold letters are wider and dark ones are not.
- **Underlined words** are found from the line under them, which is taken out before measuring the weight. The edge of a frame, longer than the text, is not an underline.
- **Size** comes from the width of the words, row by row: a title and its subtitle can be in the same box. All this is measured at 200 DPI at most, whatever the DPI chosen for the reading.
- **Paragraphs**: a line ends a paragraph if the first word of the next one would have fitted on it. Alignment (left, centred, right, justified) and indents come from the position of the lines. A paragraph is justified when its lines, except the last, end at the same place: they are compared with each other, so it works also in a narrow box beside a picture, or where the text goes around it. A paragraph of two lines has only one to look at, so the width of its spaces and the paragraphs nearby decide: on a page that mixes justified and ragged text it can be taken for ragged.
- **Lists**: bullets, numbers, letters and Roman numerals, with their levels. If the model leaves out the number of an item, its ink is read again on its own. In Word they are native lists: adding an item renumbers the others. Markdown only has bullets and numbers, so letters and Roman numerals are written after a bullet.
- **Tables and formulas**: the text of a table has the size measured on the scan. Formulas take the usual size of the text in the page, so one that was larger in the original comes out smaller; in PDF and DOC there is one size for all the formulas of the document.

Struck-through text is not recognised, nor are bold and underlined words inside table cells. A single underlined word of one or two letters can be missed. With a font very different from Arial and Times the size is the one that gives words of the same width. At 100 DPI strokes are about one pixel wide: grey or coloured bold text can come out regular.

## API

The interface uses only this API. The interactive list, with every field, is at <http://localhost:8080/docs>.

| Request | Use |
|---|---|
| `GET /api/config` | models of each list with their state, languages, sheets |
| `POST /api/{list}/{id}/pull` | download a model of `layouts`, `models`, `formulas`, `descriptors`, `deciders` or `similarities`. `DELETE` stops it |
| `POST /api/documents` | load a file (`file`, `sheet`) |
| `POST /api/documents/{id}/layout` | prepare the pages and find the boxes (`dpi`, `layout`, `language`, `sheet`). `GET` tells how far it is, and gives the boxes |
| `PUT /api/documents/{id}/layout/pages/{n}` | boxes of a page, corrected |
| `POST /api/documents/{id}/runs` | read the document (`model`, `mode`, `descriptions`, `descriptor`, `decider`, `similarity`) |
| `GET /api/runs/{id}` | state, blocks, comparison and metrics of a result |
| `PUT /api/runs/{id}/descriptions`, `POST /api/runs/{id}/pictures` | [descriptions](descriptions.md#descriptions-when-you-want-them) of all the pictures, or of some |
| `POST /api/runs/{id}/verify` | check again, with other types of boxes or another `similarity` |
| `GET /api/runs/{id}/download/{format}` | `docx`, `doc`, `pdf`, `markdown` |

Errors and warnings are a key with its arguments, such as `{"key": "model_missing", "args": {"model": "GLM-OCR"}}`: the texts are in `app/static/locales/`. Requests with the `Origin` of another site are refused.
