# Finish the ad kit with your own artwork

1. Open **Review** in your private Ad to Text campaign.
2. Under **Use your own ad images**, upload a different picture for each ad. A and B must be 1080 × 1920 pixels. C and D must be 1080 × 1080 pixels. Use PNG, JPEG or WebP files up to 10 MiB per image.
3. Check the four previews. You can replace or remove an image before approving.
4. Confirm you have permission to publish the exact images and approve the campaign. This path uses a generation cap of $0. You control when to place the ads.

Changing an image clears the previous approvals. An incomplete set can be saved as a draft. To request paid generation instead, remove the supplied set first.

## Service contract

The browser uploads each file and its `variant` to `/api/ad-to-text/assets` for the active campaign. The draft records the four private IDs as `artA`, `artB`, `artC` and `artD`. The revision freezes those IDs and explicit `suppliedArt` approval. The paid generation flag is false and its cap is zero.

The worker retrieves each frozen image from the signed `/api/ad-to-text/art` route using its active lease, verifies the digest, and caches a private copy in the run journal. The full set passes format, exact dimensions, and duplicate-art checks before any ad image upload. Resume uses the cached files only when they still match the stored run, plan, asset identity and digest. The generated kit and all four tracking links follow the normal campaign verification and delivery gates. The private operator manifest remains supported for full four-file sets and the separately approved paid configuration.
