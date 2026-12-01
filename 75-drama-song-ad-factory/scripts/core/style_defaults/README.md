# style_defaults - maintainer note

This folder holds the look defaults, the mode-file loader and the client
wording guard. This note is for maintainers. It used to sit in
`references/CLIENT-GUIDE.md`; a client reads that guide, so the code names live
here instead. The client guide says only: "Each look is described the same way
everywhere, so what you read here is what you get."

**Every look's own words are the only words.** Each look's mode file carries a `client_wording` line, and the guide's bullet for that look must equal it, whitespace and letter case aside. The document guard fails on drift (`CLIENT_WORDING_DRIFT`, `style_defaults.client_wording.check_guide_wording`), so the guide and the mode file can never describe the same look two different ways. The hybrid looks carry no `client_wording` line of their own: each is described by its own bullet above, drawn from the modes it switches between in its `looks/<look>.json` `modes` order.
