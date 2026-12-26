# Document Intelligence System user manual

The Document Intelligence System reads invoices for you. You upload a PDF, a scan, a photo or a spreadsheet. The system pulls out the invoice number, date, supplier, customer, amounts and line items, checks that the numbers add up, and shows you where each value came from on the page. You review anything that looks wrong, fix it, and can then search your documents or compare two sources.

Technology behind each feature: [tech-stack.md](tech-stack.md). Design and data model: [architecture.md](architecture.md).

## Contents
1. [The big picture](#1-the-big-picture)
2. [Create an account and sign in](#2-create-an-account-and-sign-in)
3. [Upload documents](#3-upload-documents)
4. [Watch processing](#4-watch-processing)
5. [Open a document: evidence, fixes and history](#5-open-a-document-evidence-fixes-and-history)
6. [What the checks mean](#6-what-the-checks-mean)
7. [Review queue](#7-review-queue)
8. [Search](#8-search)
9. [Compare two sources](#9-compare-two-sources)
10. [Privacy and safety](#10-privacy-and-safety)
11. [Limits](#11-limits)
12. [Troubleshooting](#12-troubleshooting)

---

## 1. The big picture

```
Upload  ->  Read  ->  Extract  ->  Check  ->  Index  ->  You review, search and compare
```

| Step | What happens | Why it exists |
|---|---|---|
| Upload | Your files are checked for type, size and safety, then queued. | Bad or unsafe files are rejected immediately with a reason, and good files in the same batch are not affected. |
| Read | Text is taken from the page. If a page is a scan or the text layer is unreadable, the system reads the image (OCR). Spreadsheets are read cell by cell. | Invoices come in many forms. Every page or sheet is saved as soon as it is read, so an interruption never means starting over. |
| Extract | An AI model turns the text into fields and line items, with the exact quote each value came from. | Turns free-form documents into structured data. Values the model cannot support with a quote are discarded instead of kept. |
| Check | Arithmetic and consistency rules run, and duplicates are looked for. | Catches errors in the document itself, not only reading mistakes. |
| Index | Text is prepared for search. | Lets you find documents by words or by meaning. |

The system never guesses a missing value. A field it cannot find stays empty, and a missing tax is not treated as zero.

## 2. Create an account and sign in

**Sign up** (page `/signup`, link "Create an account" on the sign-in page)
1. Choose a username, 3 to 64 characters. Letters, numbers and `. _ - @ +` are allowed, so an email address works.
2. Choose a password of at least 10 characters. It must not be a common password, only digits, or similar to your username. A checklist ticks off as you type and the bar shows strength.
3. Type the password again. A message appears at once if the two do not match (passwords are case-sensitive).
4. Select **Create account**. You are signed in straight away.

**Sign in** (page `/login`): enter username and password. **Show** reveals the password while you type.

**Sign out** is in the top-right corner.

Good to know:
- Each account sees only its own documents, records and comparisons.
- Too many wrong passwords temporarily blocks further attempts for that username. Wait about 15 minutes.
- Sign up can be turned off by the owner of the server. If it is, the sign-up page says so and you need an account from them.

## 3. Upload documents

Go to **Upload**.

1. Drag files onto the dashed area, or select **Browse files**. You can send many files at once.
2. A moving highlight shows while the files are being sent.
3. A **Last upload** table appears with one line per file: accepted, or rejected with a reason.

Accepted types: **PDF, JPG, PNG, TIFF, XLSX, XLS, CSV**. The system checks the actual contents, not just the file name, so a text file renamed to `.pdf` is rejected.

Other rules:
- Exactly identical files that you uploaded before are recognised and marked "identical file already uploaded".
- Over-size files, files whose contents do not match their type, and spreadsheets with macros or unsafe contents are rejected at upload with a plain-language reason. Password-protected or corrupt PDFs and images are accepted but then show as **failed** with the reason ("PDF is password-protected. Remove the password and re-upload.").

## 4. Watch processing

Under **Batch progress** each file shows a status and a progress bar (for example "reading, 3/12 units"). The list under **Processing history** keeps all your documents and can be filtered by file name, supplier, customer, invoice number, currency, dates, amounts, status, review state and file type.

| Status | Meaning |
|---|---|
| queued | Waiting for a free worker. |
| processing | Being read, extracted, checked or indexed (the stage is shown). |
| completed | Finished. |
| partial | Usable, but some pages or invoices could not be processed. The reason is shown. |
| failed | Could not be processed. The reason is shown, and **Retry processing** is available on the document page. |
| rejected | Refused at upload. The reason is shown. |

You can leave the page and come back. Processing continues on the server, and the lists remember where you were. If the server restarts during processing, unfinished documents resume from the last saved page.

Speed depends mostly on the AI service's rate limit, so a large batch takes a while.

## 5. Open a document: evidence, fixes and history

Select a file name to open it.

**Left side: the source.** The original page or sheet. For PDFs and images you can move between pages with **Prev page** and **Next page**. For spreadsheets the relevant cells are shown.

**Right side: the extracted invoice(s).** If a file holds several invoices, each is its own block.
- **Fields**: invoice number, date, supplier, customer, subtotal, tax, total and currency.
- **Evidence**: under every field is a `source p1` button with the exact quote the value came from. Select it to jump to that spot on the page and highlight it. This is how you verify a value in seconds.
- **Messages in red or amber** under a field explain a problem (see [section 6](#6-what-the-checks-mean)).
- **Line items**: description, quantity, unit price and amount. Use **Add line** or the **x** button to change them.

**Correcting a value**
1. Edit the field or line items.
2. Select **Save changes**. The checks run again at once.

Every change is kept in **Audit history**: who changed what, the old value and the new value. The original extraction is never overwritten, so you can always see what the system first read.

If someone else changed the same invoice while you were editing, your save is refused and you are asked to reload, so nobody's work is silently lost.

Saving a correction also refreshes search for that invoice, and marks any comparison that used it as **stale** until it is recomputed.

**Mark review resolved** tells the system you have looked at the warnings and accept the invoice as it is.

**Retry processing** (failed or partial files) runs the file again. Pages already read are reused.

## 6. What the checks mean

Checks use exact decimal arithmetic, not approximations. A difference up to a small tolerance (0.01 by default) is accepted.

| Message | Meaning | What to do |
|---|---|---|
| Missing field | A needed value was not found. | Check the source. Add the value if it is on the page. |
| Invalid date | The date is ambiguous or not a real calendar date. It was not guessed. | Enter it as YYYY-MM-DD. |
| Invalid number | A value could not be read as a number. | Correct the amount. |
| Uncertain field | The reading was low confidence (for example a poor scan). | Compare with the source and fix if needed. |
| Line amount mismatch | Quantity x unit price does not equal the line amount. | Fix the line or the printed amount. |
| Subtotal mismatch | The sum of the lines does not equal the subtotal. | Look for a missing or wrong line. |
| Total mismatch | Subtotal + tax does not equal the total. | Check tax and total. |
| Unverifiable total or lines | The check could not run because tax or line amounts are missing. This is information, not an error. | None needed. The system does not assume a missing tax is zero. |
| Negative amount | An amount is negative (for example a credit note). | Confirm it is intended. |
| Duplicate invoice | The same invoice number and supplier already exists in another of your documents. It is an **error** when at least two of date, total and currency also match, otherwise a **warning**. Two files you deliberately compared are not flagged. | Decide which one to keep. Nothing is deleted for you. |
| Duplicate within file | Two invoices in the same file share an invoice number. | Check whether a page was repeated. |
| Uncertain invoice boundary | In a multi-invoice file the system was not sure where one invoice ends. | Confirm the pages belong together. |

Severity: **error** (numbers disagree), **warning** (needs a look), **info** (nothing wrong, but a check was not possible).

## 7. Review queue

**Review queue** lists the invoices that have errors or warnings and are not yet resolved, so you do not have to open every document. Each row shows the invoice number and file, supplier, total, how many errors and warnings, and the reasons. Select the invoice number to open it, fix it or mark it resolved. When the list is empty it says "Nothing waiting for review."

## 8. Search

Go to **Search**, type a query, choose a mode and select **Search**.

| Mode | Best for | How it works |
|---|---|---|
| Keyword | Exact things: invoice numbers, part numbers, names. | Matches the words. Codes such as `INV-0042` are not altered. |
| Semantic | Ideas: "late delivery penalty", "hardware purchase". | Finds text with similar meaning even with different words. |
| Hybrid | Everything. | Combines both and ranks the results together. |

Results show the document, the matching passage with highlighted words, and a link to open it. You only ever see your own documents. If the meaning-based model is not ready yet (first start), semantic search says so and keyword search keeps working.

Corrected values are re-indexed, so search reflects your fixes.

## 9. Compare two sources

Use **Compare** to check that two sources agree, for example a PDF invoice against the supplier's spreadsheet.

1. Choose a **Left source** and a **Right source** from your processed documents.
2. Select **Start comparison**.

Supported pairs: PDF with PDF, PDF with Excel or CSV, and Excel or CSV with Excel or CSV.

How invoices are matched: by normalised invoice number **and** supplier. The same number under a different supplier is never matched silently.

Result for each invoice:

| Result | Meaning |
|---|---|
| matched | All compared fields agree. |
| mismatched | At least one field differs. Each difference shows both values and where each came from (page or cell). |
| missing on left / right | The invoice exists on only one side. |
| ambiguous | More than one possible counterpart. |
| unverifiable | A value needed for the comparison is missing. |

Fields compared: date, supplier, customer, currency, subtotal, tax, total and line items.

**Ambiguous matches:** choose the right counterpart and select **Confirm pairing**, or select **No counterpart**. Your choice is remembered.

**Stale comparisons:** if you correct an invoice that a comparison used, the comparison is marked **stale**. Recompute it to see the new result. Every run is kept, so you can see how the answer changed.

## 10. Privacy and safety

- Your documents are private to your account.
- To extract fields, the **text of your documents is sent to the configured AI service**. On a free tier this service may use the text to improve its products. Use **synthetic or non-sensitive documents** unless the owner of your server has a private arrangement. Reading scans (OCR) and the meaning-based search model run on the server itself and do not send anything out.
- Files are stored on the server under random names. Your original file name is only a label.
- Passwords are stored hashed. Sessions use secure cookies with request forgery protection.

## 11. Limits

These are defaults and can be changed by the server owner.

| Item | Limit |
|---|---|
| File size | 200 MB |
| PDF pages | 1,500 |
| Image size | 60 million pixels |
| Spreadsheet | 5 million cells |
| Wrong sign-in attempts | 5 per username per 15 minutes from one device |
| New accounts | 10 per hour per network address |

## 12. Troubleshooting

| Problem | What to try |
|---|---|
| File stays "queued" | The processing service is busy or stopped. Wait, then ask the server owner. |
| "LLM not configured" | The server has no AI key set. Reading and OCR still work, but extraction needs the key. |
| Slow or "retrying" | The AI service rate limit. Files retry automatically, or use **Retry processing**. |
| Garbled characters in a quote | A PDF with a damaged text layer (common with some Bangla documents). The system re-reads damaged lines with OCR where it can and removes broken characters otherwise. Check the page image. |
| Semantic search unavailable | First start is still downloading the search model. Use Keyword meanwhile. |
| "CSRF check failed" | Reload the page and try again. |
| Cannot sign in | Check case and spelling. After several failures wait about 15 minutes. |
