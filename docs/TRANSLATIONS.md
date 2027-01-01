# Page language (offline translation)

Every screen can be shown in English (default), French, Spanish, Portuguese, Arabic (right to left), Twi and Hausa.
Pick a language from the globe icon in the top bar, or from the small selector on the sign-in page. The choice is
remembered on that device (a cookie called `ui_lang`). Nothing is sent to any outside service: the translations
are files inside the app.

## How it works
* `translations/<code>.json` holds the translations: the English text on the left, the translation on the right.
* The browser loads the chosen file from `/i18n/<code>.js` and replaces text, placeholders, titles, aria-labels,
  alt text and button values, including anything the page adds later (tables, pop-ups, messages).
* Text with no translation simply stays in English, so a gap never breaks a page.
* Names, products, customers, amounts and dates come from your data and are not translated.

## Correcting a translation
1. Open `translations/<code>.json` in any text editor (save as UTF-8).
2. Change the text on the right of the colon. Keep `{0}`, `{1}` where they are; they stand for a number or name.
3. Save. The change shows up at the next page load, no restart needed (clear the browser cache if it is slow to appear).

The Twi and Hausa wording was prepared without a native-speaker review. Please have a native speaker read
`translations/tw.json` and `translations/ha.json` before relying on them in front of customers.

## Adding new text later
When you add new screens or wording, run `python scripts/i18n_extract.py` (refreshes `translations/en.json`), then add
the new lines to each language file. Anything you skip stays in English.

## Keeping text out of translation
Add `class="notranslate"` (or `translate="no"`, or `data-notranslate`) to an element.

## Receipts, invoices, PDFs and e-mailed summaries
These follow the **business's document language**, set on the Business Profile page ("Language of receipts, invoices and
e-mailed summaries"), not the language of the screen. A cashier whose screen is in Arabic therefore still prints an
English receipt for an English-speaking customer if that is the business setting.
* Receipts and invoices on screen: a language picker (top corner, never printed) changes just that document
  (`?lang=fr` on the address). Works for every language, including Arabic right to left.
* PDF files (single sale, sales report, inventory history): French, Spanish and Portuguese. Arabic, Twi and Hausa print
  in English because the standard PDF fonts have no such letters.
* E-mailed sales summaries (subject, text and HTML): every language.
* Month names in dates stay in English.

## Not translated (on purpose)
Spoken voice control and replies (English only), chart date labels, month names.

## Adding another language
Add a line to `LANGUAGES` in `AIBusinessAssistant/uilang.py` and create `translations/<code>.json`.
