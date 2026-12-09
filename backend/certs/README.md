# GigaChat public CA certificates

Source: [Sber Developer — Использование сертификатов НУЦ Минцифры в GigaChat](https://developers.sber.ru/docs/ru/gigachat/certificates). Both PEM files were downloaded from `https://gu-st.ru/content/lending/` with normal HTTPS certificate validation. They are public CA certificates, not private keys or production credentials.

The backend image appends them to the current `certifi` bundle at `/etc/ssl/certs/copilot-gigachat-ca.pem`. Only `GigaChatProvider` uses this bundle through `COPILOT_GIGACHAT_CA_BUNDLE`; the OS-wide trust store is not changed.

| Certificate | SHA-256 fingerprint | Valid until (UTC) |
|---|---|---|
| Russian Trusted Root CA | `d26d2d0231b7c39f92cc738512ba54103519e4405d68b5bd703e9788ca8ecf31` | 2032-02-27 |
| Russian Trusted Sub CA | `bbbde2103e790b999ec62bd03cf625a5a2e7c316e10afe6a490eedead8b3fd9b` | 2027-03-06 |

The Sub CA expires soon after the RC3 preparation date. Release operations must check for a renewed official Sub CA before that date and must not disable TLS verification as a workaround.
