---
name: whatsapp-desktop
triggers: whatsapp, message, chat, bhejo, msg, call, video call, contact
apps: whatsapp
description: Fast, verified contact search and messaging in WhatsApp Desktop
---
- First bring WhatsApp up with `open_app("whatsapp")` or `focus_window("WhatsApp")`.
- Search & open a contact/group (do NOT fire all steps blindly in one turn!):
  1. Prefer TYPE_ID with the tagged Search edit and the requested contact. Pulse replaces and checks its value. Inspect fresh results before selecting a unique exact match. If ambiguous, ask the user and stop. If accessibility is unavailable, click the Search box using `click_element` `[id]` if tagged (preferred over `ctrl+f`, which can fail in some WhatsApp builds).
  2. For manual fallback only, before typing a new name, ALWAYS clear old text: `hotkey(["ctrl", "a"])` then `key("backspace")`.
  3. For manual fallback only, `type_text("Contact Name")` and wait (`wait(800)`).
  4. Select the unique exact match using its labeled control. Never press Enter.
- Draft only, including requests to send.
  1. Verify the opened chat title matches the recipient.
  2. Use TYPE_ID on the labeled message composer, then stop. Leave sending to the user.
  3. Never read back the draft, press Enter, or activate Send.
