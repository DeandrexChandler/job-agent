# Workday

- Escape on a dropdown can navigate away from the step. Never press it.
- Multiselect prompts need two real clicks: one to open, one on the option. Read back the chip that appears.
- Searchable prompts (school, country, "how did you hear") need a real Enter inside the prompt's own search box to run the search. This is the only allowed Enter. Press it only in that search box, then click the result, then confirm the page did not change step.
- "Autofill with resume" often pastes the Projects section into the last role's description and splits bullets mid-sentence. Replace each role description with that role's bullets, then check the Review page text for project names under any role.
- Re-editing a saved textarea can silently revert to the old value. Focus it, call `select()` on it, then CDP `Input.insertText` with the new text (real input), Save and Continue, then verify on the Review page rather than in the live field.
- Read the Review page text after autofill: each role description holds only that role's bullets, one per line, with no project names or a "Projects" heading under any role, and dates and "currently work here" match the resume. Report the Review text, not the live field value.
- Never press Tab while a dropdown is open: it commits the highlighted first option.
- Date spinbuttons need a real `fill`; the native value setter that is fine for text boxes breaks them.
- Option labels in skill and field-of-study prompts are not guessable ("Python (Programming Language)", "React.js"). Read the rendered options and match their text.
- Some prompts that look hierarchical are flat lists (`data-automation-id="promptLeafNode"`). Read the automation id before looking for children.
- Click Save and Continue as soon as a step is complete; only saved steps survive an accidental navigation.
