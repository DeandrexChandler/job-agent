# All sites

- Read the whole job description, not the preview. Some postings ask applicants not to use generative AI; surface those to the user and do not auto-fill them.
- An on-page "thank you" regex is not proof of submission. Survey and EEO text often say "thank you". Confirm by URL change plus an email receipt.
- Some portals send no receipt at all. Record that in the tracker notes instead of waiting.
- Conditional fields appear after answers. Take a new snapshot after each answer that could reveal more fields.
- Chrome autofill and job extensions (Simplify, JobRight and similar) can write the user's saved values into a field the first time it gets focus, racing your own typing. In one dry run the Email box read back as the saved Gmail address with the intended address appended. Read back every field after filling it, and fill it again if it does not match exactly. Never click an extension's or the portal's "Autofill" button; the one exception is "Fill with AutoInternship" (SKILL.md, AutoInternship).
- Extension panels sit on top of the page and show the user's real name and resume. Crop screenshots to the form.
- Values set from JavaScript look filled and are not registered. Click, type with real input, and click the popup option that appears for autocomplete, location and school fields. For radios and checkboxes, a real click on the visible control; `.checked = true` does not count.
- Text that arrives through `type_text` into a long box can be slow; CDP `Input.insertText` after a click is real input too, and the fallback for long answers that `fill` would set from JavaScript.
- Never reload a filled tab; on most ATSs it drops every unsaved answer.
- Multi-page and unfamiliar ATSs: after each step, check email for a receipt before you say "not submitted".
- - A button labelled Submit can be a step-continue button, and a Next can record the application. Report what the button looks like it does and treat both as final.
