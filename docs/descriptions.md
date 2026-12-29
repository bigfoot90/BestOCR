[Documentation](README.md)

# Captions and descriptions

Pictures, charts, stamps and signatures stay in the document as they are on the sheet. With **Descrivi gli elementi grafici** (describe the graphic elements) a model also writes a sentence about each of them, in Italian, under the picture.

![The stamp and the signature with their descriptions](images/described.png)

| | Described? |
|---|---|
| Images and charts without a caption | yes |
| Images and charts with [their own caption](#captions) | no, unless [you ask for it](#descriptions-when-you-want-them) |
| Stamps and signatures | yes |
| Tables and formulas | only if their transcription failed or is incomplete: otherwise their content is already in the document |
| In the content mode | every picture, also with a caption, because who has only the text cannot see it |

The model that describes is chosen apart from the one that reads, and the text of a picture is the same in every version of the document. [Why](decisions.md#descriptions-from-a-separate-model).

## Captions

Before describing an image or a chart, the app looks for its caption among the text boxes:

1. A position rule solves the obvious cases: a box classified as a caption, or a label such as "Figure 1", close and aligned.
2. With **Solo posizione** (position only), chosen at start in **Modello decisionale** (decision model), this is all: no model is needed, and the other pictures are described.
3. If you choose a model there, such as **Jev-Vision 2B**, it decides in the cases that the rule leaves open. It sees the figure and the nearby texts, numbered, and says which one is the caption, or none. It takes about 4 seconds per figure on 4 cores.

If there is a caption, no description is generated. A bare label such as "Figure 1" is not enough. The chosen box and the confidence of the model are shown in the details of the figure.

With a result on screen, another decision model looks for the captions again: pictures that turn out to have one lose their description, and the others get it. The answers of each model are kept, so going back is immediate.

The rule alone never took the wrong text in a small trial, 21 pictures of public pages: it found the caption of 4 of the 8 that had one, and none for the other 13. A caption that it does not see only costs a description that was not needed.

The licence of Jev-Vision is stated as "mixed-source-research": the authors release it for research and ask users to check the terms before any commercial use. The alternative in the list, Qwen3-VL 2B, is under Apache 2.0 and already downloaded for the descriptions, but less accurate in our small trials. Both can take a sentence beside a picture for its caption: if a description is missing, [ask for it](#descriptions-when-you-want-them).

## Descriptions when you want them

The document does not have to be read again to add or remove descriptions. With a result on screen, in both modes:

- **Descrivi gli elementi grafici**, in the settings or in the right click on the page, works at once. Switched on, it describes the pictures that need it, following the rules above. Switched off, it takes off the descriptions it has added.
- **Right click on a picture** has **Genera la descrizione** (describe) and **Togli la descrizione** (take off), for that picture only. To do it for several, add them to the selection with Ctrl + click (⌘ on a Mac) or from the menu, then right click on one of them. The box can be clicked on the original or on the result.
- What you ask for in this way does not depend on the option: a picture is described even if it has a caption of its own, and the description stays when the option is switched off. A picture whose description you took off stays without it until the option is switched off and on again.
- **Modello delle descrizioni** (model of the descriptions): with the option on, choosing another one has them all written again.

Every description written is kept with the document, even when it is not shown, so putting it back is immediate and choosing the first model again costs nothing. The other versions of the comparison always follow. Downloads hold what is on screen at that moment, and the fidelity does not change, because the check leaves the descriptions out.

While the descriptions are being written you can ask for others or take some off: those asked for one by one go first. After a stop, or if a model fails, the notice above the document has a button for the missing ones.

The API has the same two operations: `PUT /api/runs/{id}/descriptions` with `{"descriptions": true}` and, if they change, `descriptor` and `decider`, and `POST /api/runs/{id}/pictures` with `{"ids": ["p1b5"], "describe": true}`.

![Right click on a picture: describe it, or take its description off](images/picture-menu.png)
