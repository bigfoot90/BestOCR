[Documentation](README.md)

# Using the app

## The two modes

The first setting says what you need from the document:

| | **Fedele** (faithful) | **Contenuto** (content) |
|---|---|---|
| For | documents whose form matters as much as the words: contracts, forms, deeds | text for a language model, a search engine or notes |
| The model reads | one box at a time | the whole page in one request, and decides order, headings and tables by itself |
| Steps | the five [below](#the-steps) | Documento and Risultato: nothing to confirm |
| Headers, footers, page numbers | kept | left out |
| Pictures, stamps, signatures | kept as images, in their place | a description where the picture was, if you want it |
| Charts | kept as images | a description and a table with their data |
| Download | DOCX, DOC, PDF, Markdown | Markdown |

**Passa a Fedele** (go to Faithful), at the top right of a result, opens the boxes of the same document, already found: confirm them to have the faithful version. Both results are kept: the mode in the settings goes from one to the other, and nothing already read is read again.

![Content mode: the page on the left, its text on the right, with descriptions and the data of the chart](images/content.png)

How the content mode works:

1. The pages are prepared and their boxes found as in the faithful mode, in a few seconds per page. Here the boxes only tell where the pictures are and which lines are headers and footers.
2. Each page is sent to the model with the request published by its authors. The answer becomes Markdown: tables as Markdown tables, or HTML when they have merged cells, and formulas in LaTeX.
3. With **Descrivi gli elementi grafici**, the model of the descriptions writes a sentence for every picture, also for those with a caption, because who has only the text cannot see them. For a chart the reading model adds a table with its data. Both are a quote (`>`) after the caption, or where the picture was. The pictures have a coloured box on the original, so that you can also [choose which ones to describe](descriptions.md#descriptions-when-you-want-them).
4. The Markdown is compared with the quick reading of PP-OCRv6 made to find the boxes. Pages with large differences are reported.

The model is **Xiaomi-OCR-0**, so there is nothing to choose: [it is the only one of the list that reads whole pages well](decisions.md#two-modes).

**Data of the charts**: the reading model copies the numbers printed on a chart. Where there are none it estimates them from bars and lines, and a note under the table says so. On four charts, a pie and grouped bars with printed values were exact, bars without values were 1-4% off, and a chart with two lines close to each other had several wrong values.

A model of `OCR_MODELS` is offered in this mode if it has a `page` request in `app/bestocr/models.yaml`. If no model of the list has one, the choice between the two modes disappears.

## The steps

This is the faithful mode. Finding the boxes and reading them are two separate jobs. The bar above the document shows where you are; you can go back at any time.

### 1. Documento

Choose the model that reads, the one that finds the boxes, sheet size, language and DPI, then drop the file. If a model is missing, this step [waits for it](#models-to-download). Here you also choose whether to describe pictures, stamps and signatures, and the models that write the descriptions, look for the captions and check the words (see [Choosing the models](configuration.md#choosing-the-models)): you can change your mind later.

![The settings, with a choice for each job](images/start.png)

### 2. Riquadri

The server turns, trims and straightens every page and finds its boxes, with a progress bar. Each page can be corrected as soon as it is ready. **Conferma e avvia OCR**, at the top right, starts the recognition of all of them. If you choose here a model that is not there, it waits for [its download](#models-to-download).

![The table is selected: its handles, and the bar to change its type or delete it](images/boxes.png)

#### Correcting the boxes

- **Move and resize**: drag a box, or one of its handles. The arrow keys move it by one pixel, with Shift by ten.
- **Add**: drag on an empty area. To draw over another box, press **Aggiungi riquadro** or N first, or hold Shift.
- **Change type or delete**: use the bar beside the selected box, the right click, or Del.
- **Undo and redo**: Ctrl+Z and Ctrl+Shift+Z. The page of the change comes back on screen.
- **Turn the page**, or go back to the uncut scan, if the automatic preparation was wrong. It works on the page whose number is in the toolbar, and its boxes are searched again.

On a touch screen the first touch selects a box and the next one drags it, so that the page can still be scrolled.

What is in no box does not reach the result: that is how to leave something out, for example a coffee stain.

### 3. Risultato

The rebuilt document, next to the original. Pages appear as they are read, box by box: the text of a box is shown while the model writes it, and a grey area stands for what is still to be read. When a page is complete its [formatting](how-it-works.md#formatting) is measured, so a bold word or a size can change at that moment. In **Contenuto** a page grows paragraph by paragraph. PP-StructureV3 reads a page in one go, so its pages appear whole.

When the last page is ready the document can be downloaded, without waiting for the descriptions: those arrive later, one by one, and can be [asked for or taken off](descriptions.md#descriptions-when-you-want-them) at any time.

![The first page while it is read: the title and a paragraph are done, the next one is being written](images/reading.png)

### 4. Verifica

What is missing or in excess compared with the original, and a value for each page (see [Verification](verification.md#verification)). Every piece has a button that goes back to its box, or adds one where there was none. **Modello di similarità** (similarity model), in the settings, [checks the words too](verification.md#checking-the-words-too).

The value of the whole document, the mean of its pages, is always visible at the top right.

![A table was left out of the boxes: it is reported, with a button to add its box](images/missing.png)

### 5. Altri modelli

Optional. Other models read the same boxes. The versions are side by side and the words that do not match in all of them are highlighted, then listed next to the crop of the original. **Usa questo risultato** makes one of them the result of the document.

![The same page read by two models, with the words that differ](images/compare.png)

### After a correction

After a correction to the boxes, the result says that it is out of date. Confirming again reads only the boxes that changed: the others, and their descriptions, are reused. The pages you did not touch are taken as they were, with their verification, and in the others only the changed boxes are checked again. This also holds if you go back while the reading is still in progress: what was already read is kept. If you put the boxes back as they were, the previous result is valid again.

## Models to download

The models that read, describe, decide and compare the words are 1 to 2 GB each, those of the layout and of the formulas are smaller. A missing one is marked **(da scaricare)**, and nothing is downloaded until you say so.

![The models of a document while they arrive: name, job and progress of each one](images/download.png)

- **In the first step** a list shows all the models that the settings ask for, if any is missing. **Scarica** downloads what is missing, with the total size beside it. The app does not go to the boxes until every model is there.
- **The file can be chosen before**: it waits in the first step, and the button becomes **Scarica e continua**. When the download ends the document goes on by itself. If you change the settings meanwhile and nothing is missing any more, press **Continua**.
- **In the other steps**, when you choose a missing model it appears in a row under the title, with its own **Scarica**. In the second step **Conferma e avvia OCR** waits for it, and meanwhile the boxes can be corrected. Beside a result the setting goes back to the model in use: choose the new one again when it has arrived.
- **In Altri modelli** every missing model has its own button.

**Annulla** stops a download. If one fails, the reason is shown with **Riprova** (try again). A download goes on even if the page is closed, but the file that was waiting has to be chosen again. A server that [cannot download](configuration.md#where-the-models-run) has to be started with its model.

## Interface

The document takes all the space left by thin bars, and the window itself never scrolls.

- **One document at a time**: **Nuova scansione** (new scan) goes back to the start, after asking if something is still running. Reloading the page returns to the document on screen.
- **Settings and metrics** are in a panel on the left, opened and closed with **Impostazioni** at the bottom left. Sheet, layout, language and DPI can be changed in the first step, the OCR model also in the second, the descriptions, their models and the similarity model always: with a result on screen they act on it, and its text is not read again. Each result keeps the models it was made with, and the settings show them when you open it. A choice with a single entry is not shown. It starts open from 1200 px wide and closed below. From 900 px it sits beside the document and your choice is remembered; below, it opens over the document.
- **Pages** are one below the other, as in a word processor: at the end of one, the next begins. The page number in the toolbar follows, and pressing it lists all the pages.
- **The minimap** on the right shows every page in small, in all the steps after the first, with its boxes in their colours and its value. A light grey layer covers the part of the sheet that is on screen. In the check and in the comparison the other boxes fade, and a thick red frame marks what to look into: missing or repeated pieces, and boxes that the models read differently. The same frame is on the sheets. The whole column is a scrollbar: click where you want to go, or drag. It is narrower below 900 px and leaves its place to the document below 480 px.
- **Side by side**, every block of the result is at the height it has in the original, and the two pages scroll together.
- **Boxes** have a colour for each kind of content: titles, columns, text, tables, images, charts, captions, formulas, signatures and stamps, headers and footers, page numbers. The legend under the document shows and hides them.
- **On small windows** only the current step keeps its name, and tools that do not fit in the toolbar move to the **⋮** menu.
- **Right click** on a box to copy its text, save its crop, see its details or filter by type, and on a picture of the result also to have it described. Right click elsewhere on the page for zoom, pages, boxes and downloads. Shift + right click, or a text selection, keeps the browser menu.
- **Keyboard**: ← and → change page, ↑, ↓, Page Up, Page Down, Home and End scroll, + and − zoom, 0 returns to automatic zoom, Esc closes. Ctrl + wheel zooms too.

![At 800 x 700: the panel is closed, and the tools that do not fit are in the menu](images/small.png)
