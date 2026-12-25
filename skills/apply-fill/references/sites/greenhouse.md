# Greenhouse

- The newer `job-boards.greenhouse.io` form labels the phone country picker "Country", with options like "United States +1". It is not a country-of-residence question.
- Option text often adds an abbreviation, for example "Bachelor of Science (BS)" for a standing answer of "Bachelor of Science". That is the same answer, not a near match. Pick the option that matches the degree exactly, never the first "Bachelor..." option. A school that is not in the list is a near match problem: leave it empty and report it.
- School lists differ per board and load asynchronously. Type the school's name (then a shorter form of it), wait 3 to 5 seconds for options, and pick the exact school. Only if it never appears after waiting, leave School empty and say so; never pick a wrong school. Education dropdowns are filled even when optional.
- Forms carry an invisible reCAPTCHA (`g-recaptcha-response`). It can challenge only when Submit is pressed. Under auto-submit, a challenge after Submit is a CAPTCHA: park.
- Dropdowns are react-select. Type to filter, scroll the option into view, recompute its rectangle, hit-test the center with `document.elementFromPoint` to make sure the option is on top, click it, then read the selected value back. A blind click at an old position has picked the wrong demographic answer on real forms. Option lists for schools load asynchronously; wait a few seconds before deciding an option is absent. Never pick a near match.
- Conditional fields appear, for example a race question after "Hispanic or Latino" = No. Rescan after each answer.
- The cover letter "Enter manually" button has the same label as the resume one. Scope to the `#cover_letter` container.
- The file input clears itself after upload. Verify the attached filename or file size shown next to it, not the input's value.
