# Marketplace app setup: signed incoming texts

Ad to Text accepts an incoming text only when Convert and Flow Go High Level signs it. That takes one Marketplace app per client. Written from vendor documentation and one private install. The tunnel rules below have not been run against a live tunnel.

## Before you start

- A developer account at marketplace.gohighlevel.com, owned by whoever will maintain this installation.
- An administrator of the client's sub-account, to approve the install.
- The receiver from [EVENTS.md](EVENTS.md), running, and a public HTTPS host name you control.
- Read [What this does not do yet](#what-this-does-not-do-yet). Do this first.

## 1. Publish the address (installer, on the receiver's computer)

The receiver listens on a private Unix socket, not a network port. A Cloudflare tunnel can forward to it. Add these rules to the tunnel's `config.yml`, above its final catch-all rule, with your host name and the value of `AD_TO_TEXT_RECEIVER_SOCKET`:

```yaml
  - hostname: texts.example.com
    path: ^/v1/webhook$
    service: unix:/absolute/path/to/rx.sock
    originRequest:
      disableChunkedEncoding: true
  - hostname: texts.example.com
    path: ^/v1/guard$
    service: unix:/absolute/path/to/rx.sock
    originRequest:
      disableChunkedEncoding: true
  - hostname: texts.example.com
    path: ^/v1/install-complete$
    service: http_status:200
```

`/v1/guard` is where the campaign workflow asks to claim a text ([EVENTS.md](EVENTS.md)); the receiver refuses it without the guard secret. Publish nothing else: `/v1/source` and `/v1/status` stay private. Run the tunnel as the same user as the receiver. Cloudflare's [configuration file page](https://developers.cloudflare.com/tunnel/advanced/local-management/configuration-file/) documents `unix:` services and requires a last catch-all rule; it shows `http_status:404` and does not say whether `200` is accepted. If the tunnel refuses it, use `http_status:404`: the person approving sees an error page after clicking Allow.

No sign-in page or browser check may sit in front of `/v1/webhook` or `/v1/guard`. The vendor cannot pass one.

## 2. Create the app (developer account owner)

In the developer portal, choose **Create App** ([vendor guide](https://marketplace.gohighlevel.com/docs/oauth/CreateMarketplaceApp/)):

1. Type **Private**, installed on a **Sub-account**. Give it a name that identifies this installation.
2. Scopes: add `conversations/message.readonly` only.
3. Redirect URL: `https://texts.example.com/v1/install-complete`.
4. Webhooks: URL `https://texts.example.com/v1/webhook`. Switch on **InboundMessage** only.
5. Save. This product never asks for the app's client secret. Do not send it to anyone.

## 3. Install (the client's sub-account administrator)

Open the app's install link, choose the one sub-account named in `GOHIGHLEVEL_LOCATION_ID`, and click **Allow**.

Install it nowhere else. The receiver refuses every other location, and the vendor may pause an address that keeps failing. Do not install twice. Trust the sub-account's installed-apps page over the developer dashboard's install count, which can lag.

## 4. Check that it works

1. A test person, whose consent you have, sends one plain text (no Priority Code) from their phone to the business number. This setup sends no reply; other automations in the sub-account may. In a one-contact pilot, use the designated test contact: texts from others are acknowledged and not counted (see the storage warning below).
2. Developer account owner: open the app's webhook log. Look for `InboundMessage` at that time, answered `200`.
3. Installer: within a few minutes, ask the receiver for its counts. Keep the guard credential out of the command line: put the single line `Authorization: Bearer <guard secret>` in an owner-only file and pass the file.

```sh
curl --unix-socket "$AD_TO_TEXT_RECEIVER_SOCKET" -H @/private/path/guard-header \
  -H 'Content-Type: application/json' -d '{}' http://localhost/v1/status
```

| What you see | Meaning |
|---|---|
| No entry in the webhook log | The vendor did not send this text. Check the install and that InboundMessage is on. For texting-app lines it is not yet confirmed that the vendor sends the event at all |
| Entry answered `400` or `503` | Wrong location, signature key or receiver problem. See [EVENTS.md](EVENTS.md) |
| Entry answered `502`, `403` or `404` | The tunnel rule, or something in front of it |
| `200`, and `destination-unresolved` went up | The text's recipient is a label and the receiver could not pick the one line. See below |
| `200`, and another count went up | Delivery works. It does not mean a text can be claimed |

`activeRoutes` is 0 until a campaign route is enabled.

## What this does not do yet

A working app delivers signed texts. Claiming one needs more, and the skill does not ship it:

- **The receiver writes every signed callback to disk, message text included, before it decides whether the text is in scope.** Copies for your own location are removed after `AD_TO_TEXT_SOURCE_RETENTION_DAYS`. In a one-contact pilot, copies of other people's texts are never removed. Do not use the tunnel rules above for a one-contact pilot unless something in front of the receiver drops other contacts first.
- **Every line** needs a source for messaging permission and conversation ownership: a private source, or, in a one-contact pilot only, CRM reads plus the owner statement (see [EVENTS.md](EVENTS.md#independent-source)).
- **Lines that record a label instead of a number** (texting apps on a phone) also need proof, for each message, of which number received it. No read in this skill provides that. Do not promise such a line until that source exists. A number bought or ported into the sub-account records the number itself and needs no such proof.

## One app per client, not a central router

Use one app per client.

- The webhook address is a setting of the app. One shared app would need one shared server that receives every client's message text and forwards it. That puts client messages on your server and makes it a single point of failure for all of them.
- A private app can be installed by at most [5 agencies](https://marketplace.gohighlevel.com/docs/MarketplacePolicies/PrivateAppInstallLimits) (sub-accounts under one agency count once). A shared app reaches that limit; one app per client does not. The same page says the vendor may count very similar apps together, so watch for its warning.
- A fault, pause or removal stays with one client.

The cost is that each client needs steps 1 to 3.
