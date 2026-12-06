# Let a client test the agent on their own WhatsApp

This uses Meta's free **test phone number**. A client messages that number from their own phone and talks to the
assistant set up for *their* business. No WhatsApp Business account, verification or payment is needed for this.

Limits of the test number (set by Meta):

- Up to **5 recipient phone numbers** at a time. Remove a tester when they are done to make room for the next.
- The chat shows Meta's test number, not the client's brand name.
- The client must message first. After that the assistant can reply freely for 24 hours.

## 1. One-time setup (about 20 minutes)

1. Go to <https://developers.facebook.com>, sign in, and open **My Apps → Create app**.
   Choose the WhatsApp use case ("Connect with customers through WhatsApp") and a Business type app.
2. Open **WhatsApp → API Setup**. Note:
   - the **Phone number ID** of the test number → `WHATSAPP_PHONE_NUMBER_ID`
   - the **temporary access token** → `WHATSAPP_TOKEN` (it expires after 24 hours; see step 5)
3. Open **App settings → Basic**, press *Show* next to **App secret** → `WHATSAPP_APP_SECRET`.
4. Deploy the server (see [HOSTING.md](HOSTING.md)) so it has a public `https://` address, then open
   **WhatsApp → Configuration → Webhook → Edit**:
   - Callback URL: `https://YOUR-HOST/webhook`
   - Verify token: any long random text; put the same text in `WHATSAPP_VERIFY_TOKEN`
   - Press **Verify and save**, then **Manage** webhook fields and subscribe to **messages**.
5. Make a token that does not expire: in **Meta Business Settings → Users → System users**, add a system user
   (Admin), **Assign assets** → your app (full control), then **Generate token** for the app with the
   permissions `whatsapp_business_messaging` and `whatsapp_business_management`. Put it in `WHATSAPP_TOKEN`.
6. Restart the server. The dashboard header should now say *WhatsApp: live*.

Keep all of these values only in the host's secret settings (or `.env`), never in the code or in chat.

## 2. Add a tester (per client, about 2 minutes)

1. Ask the client for the mobile number they will test from.
2. In **WhatsApp → API Setup → To → Manage phone number list**, add their number.
   Meta sends a code to their WhatsApp; ask them for the code and enter it.
3. Point their number at their business profile (the file name in `businesses/`, without `.json`):

   ```bash
   curl -u staff:$DASHBOARD_PASSWORD -X POST https://YOUR-HOST/api/routes \
        -H 'Content-Type: application/json' \
        -d '{"phone": "+44 7700 900123", "business": "infinity-dental"}'
   ```

   `GET /api/routes` lists the current mapping. Send `"business": ""` to remove one.
4. Send the client the test number (shown on the API Setup page) and a short note:

   > Save this number and send it a WhatsApp message as one of your customers would, for example
   > "How much is an implant?". The assistant answers with your own treatments and prices.
   > Your team view is at https://YOUR-HOST/?b=infinity-dental (login details below).

5. Watch the conversation live in the dashboard (`/?b=<slug>`), and take over at any point to show the handoff.

Numbers without a route go to the main business in `data/business.json`.

## 3. When they are done

Remove their number from Meta's recipient list and from `/api/routes` so the slot is free for the next client.

## Going live for a paying client

For their real number they need their own WhatsApp Business Account: add and verify their phone number in the
same app (or in their own Meta app), complete business verification, and add a payment method. Then set
`WHATSAPP_PHONE_NUMBER_ID` and `BUSINESS_FILE` for their own deployment.
