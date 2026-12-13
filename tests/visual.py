"""Visual check of every screen at three window sizes: run before shipping any UI change, then LOOK at the images.

    python3 tests/visual.py http://localhost:4790 [out-folder]

Takes a screenshot of each page (Dig, Downloads and its tabs, Soulseek with a conversation open, every Settings
tab, Pick a copy, first-run setup) at 1440x900, 1024x700 and the phone size, and fails if a page throws an
error, scrolls sideways, or has text running out of its box. It never plays anything, so it doesn't take over
playback from an open Digger window."""
import os
import sys

from playwright.sync_api import sync_playwright

SIZES = {"wide": (1440, 900), "narrow": (1024, 700), "phone": (390, 844)}
if os.environ.get("SIZES"):                      # e.g. SIZES=1148x800,1920x1080
    SIZES = {x: tuple(map(int, x.split("x"))) for x in os.environ["SIZES"].split(",")}
PAGES = [
    ("dig", []),
    ("downloads", ["click:.rnav[data-go=dl]"]),
    ("downloads-check", ["click:.rnav[data-go=dl]", "click:[data-dltab=check]"]),
    ("soulseek", ["click:.rnav[data-go=sl]", "click:#msg-list .conv"]),
    ("settings-play", ["click:.rnav[data-go=set]"]),
    ("settings-slsk", ["click:.rnav[data-go=set]", "click:#settings .stabs button[data-tab=slsk]"]),
    ("settings-devices", ["click:.rnav[data-go=set]", "click:#settings .stabs button[data-tab=devices]"]),
    ("pick", ["js:openChoose({id:0,artist:'Artist',title:'A long track title (Some Remix)',query:'q',results:[{user:'someone',"
              "path:'@@x\\\\Music\\\\Artist - A long track title (Some Remix).wav',ext:'wav',bitdepth:16,samplerate:44100,"
              "length:400,size:70000000,free:true,speed:900000}]})"]),
    ("setup", ["js:maybeWelcome(true)", "js:wStep(2)"]),
]
PHONE_SKIP = {"settings-play", "settings-slsk", "settings-devices", "soulseek"}     # phone reaches these differently

CHECK = """() => {
  const out = [];
  for (const id of ['dlpanel', 'settings']) {             // a page must fill the space right of the menu
    const el = document.getElementById(id), r = el && el.getBoundingClientRect();
    if (r && r.width > 0 && getComputedStyle(el).position === 'fixed' && innerWidth > 760 && r.right < innerWidth - 2)
      out.push(id + ' stops ' + Math.round(innerWidth - r.right) + 'px short of the right edge');
  }
  if (document.documentElement.scrollWidth > innerWidth + 1) out.push('page scrolls sideways: ' + document.documentElement.scrollWidth + 'px');
  for (const el of document.querySelectorAll('body *')) {
    const cs = getComputedStyle(el);
    if (cs.display === 'none' || cs.visibility === 'hidden' || !el.offsetParent && cs.position !== 'fixed') continue;
    if (el.children.length || !el.textContent.trim()) continue;
    const r = el.getBoundingClientRect();
    if (r.width < 2 || r.height < 2) continue;
    if (el.scrollWidth > el.clientWidth + 2 && !['hidden', 'clip', 'auto', 'scroll'].includes(cs.overflowX) && cs.textOverflow !== 'ellipsis')
      out.push('text overflows: ' + el.tagName.toLowerCase() + (el.id ? '#' + el.id : '') + ' "' + el.textContent.trim().slice(0, 40) + '"');
  }
  return out.slice(0, 12);
}"""


def run(url, out):
    os.makedirs(out, exist_ok=True)
    problems = []
    with sync_playwright() as p:
        b = p.chromium.launch()
        for size, (w, h) in SIZES.items():
            for name, steps in PAGES:
                if size == "phone" and name in PHONE_SKIP:
                    continue
                pg = b.new_page(viewport={"width": w, "height": h}, is_mobile=size == "phone", has_touch=size == "phone")
                errs = []
                pg.on("pageerror", lambda e: errs.append(str(e)))
                # a real window carries leftovers from earlier versions (e.g. the old drawer dragged to a width)
                pg.add_init_script("try { localStorage.setItem('digger.dlWidth', '900') } catch (e) {}")
                pg.goto(url, wait_until="domcontentloaded")
                pg.wait_for_timeout(2500)
                pg.keyboard.press("Escape")
                if size == "phone":                    # no menu on the left on a phone: the Downloads button instead
                    steps = [x.replace(".rnav[data-go=dl]", "#btn-dl") for x in steps]
                for st in steps:
                    try:
                        if st.startswith("click:"):
                            pg.click(st[6:], timeout=4000)
                        else:
                            pg.evaluate(st[3:])
                    except Exception as e:
                        errs.append(f"step {st[:40]}: {str(e).splitlines()[0][:120]}")
                    pg.wait_for_timeout(1300)
                path = os.path.join(out, f"{name}-{size}.png")
                pg.screenshot(path=path)
                for x in errs + pg.evaluate(CHECK):
                    problems.append(f"{name} @ {size}: {x}")
                pg.close()
        b.close()
    print("\n".join(problems) or "no problems found")
    print("screenshots:", out, "- look at every one before shipping")
    return not problems


if __name__ == "__main__":
    sys.exit(0 if run(sys.argv[1] if len(sys.argv) > 1 else "http://localhost:4790",
                      sys.argv[2] if len(sys.argv) > 2 else "/tmp/digger-visual") else 1)
