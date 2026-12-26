
import sys, collections
from playwright.sync_api import sync_playwright, TimeoutError as TE
HTML='<button id=b>x</button><input type=file id=f>'
BUSY='(ms)=>{setTimeout(()=>{const t=performance.now();while(performance.now()-t<ms);},0)}'
with sync_playwright() as p:
    b=p.chromium.launch()
    print(b.version)
    for armed in (False,True):
        for key in ("Enter","Space"):
            for ms in (0,150,400):
                r=collections.Counter()
                for _ in range(12):
                    pg=b.new_page(); pg.set_content(HTML)
                    if armed:
                        pg.on("filechooser", lambda c: None); pg.evaluate("1")
                    pg.focus("#b"); pg.keyboard.press("Tab")
                    assert pg.evaluate("document.activeElement.id")=="f"
                    if ms: pg.evaluate(BUSY,ms)
                    try:
                        with pg.expect_file_chooser(timeout=1500): pg.keyboard.press(key)
                        r["opened"]+=1
                    except TE: r["TIMEOUT"]+=1
                    pg.close()
                print("armed" if armed else "as-is",key,"busy",ms,dict(r),flush=True)
    b.close()
