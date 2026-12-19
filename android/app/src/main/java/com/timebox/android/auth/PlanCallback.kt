package com.timebox.android.auth

import com.timebox.android.BuildConfig

// The browser only brings the existing task forward. Credentials stay on the loopback socket.
internal fun planCallbackResponse(approved: Boolean): ByteArray {
    val app = BuildConfig.APPLICATION_ID
    val link = "intent://chatgpt-return#Intent;scheme=$app;package=$app;end"
    val title = if (approved) "Finish connecting" else "Access not granted"
    val detail = if (approved) "Return to Timebox to finish connecting your ChatGPT plan." else
        "Return to Timebox to try again when you’re ready."
    val page = """
        <!doctype html>
        <html lang="en"><meta charset="utf-8">
        <meta name="viewport" content="width=device-width, initial-scale=1">
        <title>$title · Timebox</title>
        <style>
        *{box-sizing:border-box}
        body{margin:0;background:#f8f8f6;color:#242625;font:1rem/1.55 system-ui,sans-serif;
          display:grid;place-items:center;min-height:100vh;min-height:100svh}
        main{width:min(100%,25rem);padding:2rem;text-align:center}
        header{font-size:.76rem;font-weight:650;letter-spacing:.16em}
        h1{font:normal 2.15rem/1.15 Georgia,serif;letter-spacing:-.035em;margin:2rem 0 .8rem}
        p,small{color:#5d5e61}p{margin:0 auto 1.6rem;max-width:19rem}
        a{display:block;background:#303331;color:#fff;padding:.9rem;border-radius:1rem;
          font-weight:600;text-decoration:none}small{display:block;margin-top:1rem}
        @media(prefers-color-scheme:dark){body{background:#191b1a;color:#fafaf8}
          p,small{color:#c5c6c4}a{background:#efefec;color:#202221}}
        </style>
        <main>
          <header>TIMEBOX</header>
          <h1>$title</h1>
          <p>$detail</p>
          <a id="open" href="$link">Open Timebox</a>
          <small>If the app doesn’t open, switch back to Timebox manually. You can close this tab.</small>
        </main>
        <script>
          history.replaceState(null, "", location.pathname);
          location.replace(document.getElementById("open").href);
        </script>
        </html>
    """.trimIndent().toByteArray()
    val headers = listOf(
        "HTTP/1.1 200 OK",
        "Content-Type: text/html; charset=utf-8",
        "Cache-Control: no-store",
        "Referrer-Policy: no-referrer",
        "Content-Security-Policy: default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'",
        "Content-Length: ${page.size}",
        "Connection: close",
    )
    return headers.joinToString("\r\n", postfix = "\r\n\r\n").toByteArray() + page
}
