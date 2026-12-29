[Documentation](README.md)

# Verification

The main risk is losing a piece of the document. When it is rebuilt the app compares two images of the whole page: the deskewed original and the rebuilt page, rendered as in the PDF you download. Nothing is read again.

1. Descriptions are removed from the compared copy, because they are not in the original. They stay in the downloaded files.
2. Outside the boxes, any group of ink in the original is a missing piece. Specks, lone lines and page frames are ignored.
3. For each box, the amount of ink in the original is compared with the ink of the same block in the rebuilt page. Position does not matter, because a paragraph may wrap differently.
4. A text with much more ink than the original, or a box inside another one, whose content would appear twice, is a piece in excess.
5. Words that a model wrote on its own are pieces in excess too (see [Words added by a model](#words-added-by-a-model)).

The **Verifica** step shows these pieces, cut out and numbered on the original, then the two pages side by side or overlaid. The type buttons leave some boxes out: after choosing, press **Ricalcola con questi riquadri** (recompute).

- **Fidelity**: content found × similar layout. It is the value beside every page; the one of the document is their mean.
- **Content found**: share of the original ink that is also in the rebuilt page. Pieces in excess lower it.
- **Missing and extra pieces**: how many parts of the original are absent, wholly or in part, and how many are repeated or too long.
- **Similar layout**: how much the ink falls in the same areas of the sheet, with a tolerance of about 2.5 mm on an A4.
- **CER and WER**: percentage of wrong characters (*Character Error Rate*) and words (*Word Error Rate*). They are the real error, computed only if you paste the correct text.

Apart from added words, a box is reported when it has lost about 15-20% of its text (25% if it has up to three lines), 35% of a table, or 60% of a formula or picture, and when it has about 35% more text. Smaller losses, such as a few words in a paragraph or one row of a large table, are not seen. The comparison does not say whether the words are right: for that see [Checking the words too](#checking-the-words-too).

![A missing table: framed in red on the page and in the minimap, with a button to add its box](images/missing.png)

## Words added by a model

A language model can write words that are not on the sheet: a sentence, a row of a table, a "not". The words of each text and table are compared with the quick reading that PP-OCRv6 made to find the boxes, already there before the OCR starts. What has no match is shown in the **Verifica** step, marked in the rebuilt page, and in red in the **Altri modelli** step.

These words are reported and stay in the document, because the quick reading can be wrong: only you, looking at the original, can be certain. Nothing is reported when:

- the added part is shorter than three letters or digits;
- the box has ink that the quick reading skipped, so the words may really be there;
- the quick reading of the box is not confident, as with handwriting;
- PP-OCRv6 has read the text: it would be compared with itself. The tables that another model reads beside it are compared;
- the box is a formula, a stamp or a picture. Formulas read differently by two models still stand out in the last step.

Measured on 402 texts and 16 tables read by the five models, all synthetic pages: single words, short phrases, rows and cells added on purpose were always found, a whole sentence in 401 cases out of 402. The 801 boxes as the models had read them gave no false alarm.

## Checking the words too

**Modello di similarità** (similarity model), in the settings, adds a second check to the comparison described above. It is chosen for each document. With a result on screen, another choice only does the check again, and the opinions already given by a model are kept:

- **Solo immagini**, `image` (default): no other check.
- **PP-OCRv6**, `pp-ocrv6`: it reads both images, and the two readings are compared character by character. It finds misread words. If the reader misreads the original it can report a difference that does not exist, and if the model and the reader make the same mistake the difference is not seen: this is more likely with PP-StructureV3, which belongs to the same family, and certain when PP-OCRv6 itself has read the document.
- **MiniCPM-OCR Jev**, `minicpm-ocr-jev`, and **Jev-Vision 2B**, `jev-vision`: a decision model (JEV) looks at each box in the original and in the result and says whether they hold the same text. The interface shows one more metric and, in the **Verifica** step, the list of boxes to check. It says whether a box differs, not where, so it is a second opinion and not a replacement.

PP-OCRv6 found all the 36 boxes altered on purpose out of 54, in Italian and Polish, in about 4 seconds per page. The JEV models take some seconds per box. Asking them about a whole page at once does not work: at that scale letters are too small.

![MiniCPM-OCR Jev has compared all the boxes. Its metric, Riquadri uguali secondo JEV (equal boxes), is in the panel](images/words.png)

## The two JEV models

| | Jev-Vision 2B | MiniCPM-OCR Jev |
|---|---|---|
| Made for | any question with a list of answers | one question: is this the right transcription? |
| Used here for | captions and similarity | similarity only: it cannot find captions |
| What it sees | the original and the rebuilt box, as one image | the original, the text and the rebuilt box |
| Formulas | not asked | yes |
| Runs in | Docker Model Runner | a container of its own, about 3 GB of RAM while it works |
| Licence | "mixed-source-research" | Apache 2.0 |
| Languages declared | English | English and Chinese |
| Alterations found | 34 of 42 | **41 of 42** |
| one character or digit changed | 12 of 14 | 13 of 14 |
| one word or cell removed | 8 of 14 | 14 of 14 |
| one word or row added | 14 of 14 | 14 of 14 |
| Right boxes reported by mistake | 2 of 14 | **0 of 14** |
| AUROC: 100 is perfect, 50 is chance | 90.6 | **98.5** |
| Time for each box, median on 4 cores | about 6 seconds | about 4 seconds |

Both saw the same 56 pairs: 14 boxes of synthetic pages (11 texts in Italian, one in Polish, a table and a formula), each right and altered in three ways. The probability below which a box is reported is 0.4 for Jev-Vision and 0.8 for MiniCPM-OCR Jev. The second was chosen on these same pairs: at 0.5 it finds 39 of 42, still without mistakes. On a three-page document read correctly it reported none of the 60 boxes, in about 5 minutes. It is a small trial, so results on real documents may differ. The alteration it missed is an *i* turned into a *j* under the sum of a formula.

The `jev` container of MiniCPM-OCR Jev starts empty and takes less than 100 MB of RAM. The model is downloaded when you confirm it (1.95 GB) and is kept in the `jev` volume. The first question loads it, and at the end of the check it leaves the memory. To use the larger version of the same model, not tried here, write `http://jev:8002@openbmb/MiniCPM-OCR-Jev-gguf:Q8_0` in `SIMILARITY_MODELS`. The same container runs any other model written with its address, one at a time.

In the API the check is `POST /api/runs/{id}/verify` with `{"similarity": "minicpm-ocr-jev"}`.

## Other metrics

- **Text found again** (content mode): share of the lines of the quick PP-OCRv6 reading that are also in the Markdown. Below 85% the page is reported, and so is one where more than a quarter of the words are only in the Markdown.
- **Words as in the PDF**: comparison with the text already in the PDF, if any.
- **Generation speed**: measured by llama.cpp, without the time spent reading the image.
- **Layout confidence**: mean of the detector scores.
- **Blocks already read**: boxes left as they were, taken from a previous reading by the same model. They take no time.

The first use of a model includes loading it into memory: to compare times, repeat the run.
