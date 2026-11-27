"""Small server-rendered pages: the demo Aadhaar eSign screen and the post-signing landing page."""

from __future__ import annotations

from html import escape

_STYLE = """
* { box-sizing: border-box; }
body { margin: 0; font-family: -apple-system, 'Segoe UI', Roboto, 'Noto Sans', sans-serif;
       background: #f4f6fb; color: #1f2937; }
.wrap { max-width: 460px; margin: 7vh auto; padding: 0 16px; }
.card { background: #fff; border-radius: 14px; box-shadow: 0 8px 30px rgba(15, 23, 42, .08);
        padding: 28px; }
.brand { display: flex; align-items: center; gap: 10px; font-weight: 700; color: #0f3d91; }
.badge { margin-left: auto; font-size: 11px; font-weight: 700; letter-spacing: .06em; color: #92400e;
         background: #fef3c7; border-radius: 999px; padding: 3px 10px; }
h1 { font-size: 20px; margin: 18px 0 6px; }
p { line-height: 1.5; margin: 6px 0; }
.muted { color: #6b7280; font-size: 14px; }
.row { display: flex; justify-content: space-between; font-size: 14px; padding: 8px 0;
       border-bottom: 1px solid #eef0f4; }
.row span:first-child { color: #6b7280; }
label { display: block; font-size: 14px; font-weight: 600; margin: 18px 0 6px; }
input[type=text] { width: 100%; font-size: 22px; letter-spacing: .5em; text-align: center;
                   padding: 10px; border: 1px solid #cbd5e1; border-radius: 10px; }
.consent { display: flex; gap: 8px; font-size: 13px; color: #374151; margin-top: 14px; }
button { width: 100%; margin-top: 18px; padding: 12px; font-size: 16px; font-weight: 600;
         color: #fff; background: #0f3d91; border: 0; border-radius: 10px; cursor: pointer; }
a { color: #0f3d91; }
.ok { font-size: 44px; color: #15803d; text-align: center; }
.error { color: #b91c1c; font-size: 14px; margin-top: 10px; }
.note { font-size: 12px; color: #92400e; background: #fffbeb; border-radius: 8px; padding: 10px;
        margin-top: 18px; }
"""


def _page(title: str, body: str) -> str:
    return (
        f"<!DOCTYPE html><html lang='en'><head><meta charset='utf-8'>"
        f"<meta name='viewport' content='width=device-width, initial-scale=1'>"
        f"<title>{escape(title)}</title><style>{_STYLE}</style></head>"
        f"<body><div class='wrap'><div class='card'>{body}</div></div></body></html>"
    )


def demo_sign_page(
    *,
    reference: str,
    name: str,
    role: str,
    mobile: str,
    document_url: str,
    signed: bool,
    error: str | None = None,
) -> str:
    header = (
        "<div class='brand'>Aadhaar eSign<span class='badge'>DEMO</span></div>"
        f"<h1>{'Already signed' if signed else 'Sign rent agreement'}</h1>"
        "<div>"
        f"<div class='row'><span>Document</span><span>{escape(reference)}</span></div>"
        f"<div class='row'><span>Signatory</span><span>{escape(name)} ({escape(role.title())})</span></div>"
        f"<div class='row'><span>Aadhaar-linked mobile</span><span>{escape(mobile)}</span></div>"
        "</div>"
        f"<p class='muted' style='margin-top:12px'><a href='{escape(document_url)}' target='_blank'>"
        "Read the document before signing</a></p>"
    )
    if signed:
        return _page("Aadhaar eSign (demo)", header + "<p class='ok'>&#10003;</p>")
    form = (
        "<form method='post'>"
        f"<label for='otp'>Enter the OTP sent to {escape(mobile)}</label>"
        "<input id='otp' name='otp' type='text' inputmode='numeric' maxlength='6' "
        "pattern='[0-9]{6}' autocomplete='one-time-code' required autofocus>"
        "<div class='consent'><input type='checkbox' id='consent' name='consent' required>"
        "<label for='consent' style='margin:0;font-weight:400'>I consent to electronically sign "
        "this document using my Aadhaar, as per the IT Act, 2000.</label></div>"
        + (f"<p class='error'>{escape(error)}</p>" if error else "")
        + "<button type='submit'>Sign document</button></form>"
        "<p class='note'>Demo mode: no OTP is sent. Enter any 6 digits. The signed document is a "
        "SPECIMEN and is not legally valid.</p>"
    )
    return _page("Aadhaar eSign (demo)", header + form)


def signed_landing_page() -> str:
    return _page(
        "Thank you",
        "<p class='ok'>&#10003;</p><h1 style='text-align:center'>Thank you</h1>"
        "<p class='muted' style='text-align:center'>Your signing session is complete. We are "
        "confirming the signature with the eSign provider. You can close this window.</p>",
    )
