#!/usr/bin/env python3
"""
Build script for Killed by AI.
Reads graveyard.json and generates index.html with:
- Pre-rendered cards in the initial HTML (for SEO indexability)
- Inline JSON data (for JS-based search/filter/sort)
- JSON-LD structured data
"""
import calendar
import json
import os
import shutil
import html
import re
import subprocess
from datetime import datetime
from pathlib import Path
from urllib.parse import quote_plus

ROOT = Path(__file__).parent
SITE_URL = "https://killedbyai.net/"
# Newsletter signups go to two database functions on Supabase (setup.sql in the private killedbyai-private repo). The key is the project's
# publishable key: it is meant to be public and can only call those two functions. With either value empty, no form
# and no /newsletter/ page are built. The KBAI_ variables override them for local previews.
NEWSLETTER_URL = os.environ.get("KBAI_NEWSLETTER_URL", "https://iiciaugvnmqkaqerglpw.supabase.co")
NEWSLETTER_KEY = os.environ.get("KBAI_NEWSLETTER_KEY", "sb_publishable_cd7mYc4sRLle7dmaZffWmw_NGbgPcUD")
NEWSLETTER_ENDPOINT = f"{NEWSLETTER_URL}/rest/v1/rpc/" if NEWSLETTER_URL and NEWSLETTER_KEY else ""
NEWSLETTER_CONSENT = "One email a week. Unsubscribe any time."
# Address published on /privacy/ for data requests. Empty = the LinkedIn contact from the about page is shown instead.
PRIVACY_EMAIL = ""
KOFI_URL = "https://ko-fi.com/killedbyai"   # reader tips; empty hides every support link
ADSENSE_CLIENT = "ca-pub-1543513895823182"   # Google AdSense publisher id; empty removes the ad script and ads.txt
PRIVACY_UPDATED = "2026-12-29"   # change when the policy's substance changes


def slugify(name):
    s = name.lower()
    s = re.sub(r"[^a-z0-9]+", "-", s)
    return s.strip("-")


def days_between(a, b):
    d1 = datetime.strptime(a, "%Y-%m-%d")
    d2 = datetime.strptime(b, "%Y-%m-%d")
    return max(0, (d2 - d1).days)


def _lifespan_parts(days):
    years, rem = divmod(days, 365)
    months, d = divmod(rem, 30)
    if months >= 12:  # rem 360-364: round up to the next full year instead of printing "12m"
        years, months, d = years + 1, 0, 0
    return years, months, d


def format_lifespan(days):
    years, months, d = _lifespan_parts(days)
    if years and months:
        return f"{years}y {months}m"
    if years:
        return f"{years}y"
    if months and d:
        return f"{months}m {d}d"
    if months:
        return f"{months}m"
    return f"{d}d"


def format_lifespan_long(days):
    """Prose form of format_lifespan ("2 years, 5 months", "1 day") for meta descriptions and FAQ answers."""
    years, months, d = _lifespan_parts(days)
    unit = lambda n, w: f"{n} {w}{'' if n == 1 else 's'}"
    if years:
        return unit(years, "year") + (f", {unit(months, 'month')}" if months else "")
    if months:
        return unit(months, "month") + (f", {unit(d, 'day')}" if d else "")
    return unit(d, "day")


def lc_label(s):
    """Title Case label -> mid-sentence form, keeping acronyms (AI, API, IT, HR)."""
    return re.sub(r"[A-Za-z]+", lambda m: m[0] if len(m[0]) > 1 and m[0].isupper() else m[0].lower(), s)


def sc_label(s):
    """Title Case label -> sentence case ("No Product-Market Fit" -> "No product-market fit"), keeping acronyms
    and whatever follows " by " (a name: "Replaced by Playground", "Replaced by Responses API")."""
    head, sep, name = s.partition(" by ")
    head = lc_label(head)
    return head[:1].upper() + head[1:] + sep.lower() + name


def company_key(name):
    """'PayPal (2026)' -> 'PayPal': a repeat layoff at the same company is a second row, not a second company."""
    return re.sub(r"\s*\([^()]*\b(?:19|20)\d\d\)$", "", name).strip()


def year(date_str):
    return date_str.split("-")[0]


def esc(s):
    return html.escape(s or "", quote=True)


GUIDES_PUBLISHED = "2026-12-18"
KILLER_INDEX_MIN = 3   # killer pages with fewer tombstones are noindexed and left out of the sitemap
TYPE_LABEL = {"app": "App", "model": "Model", "service": "Service", "startup": "Startup", "hardware": "Hardware"}
DEATH_LABEL = {"model-upgrade": "Model deprecation", "product-killed": "Product killed", "startup-failed": "Startup failed",
               "acqui-hired": "Acqui-hired", "feature-removed": "Feature removed", "hardware-failed": "Hardware discontinued"}
NEW_DAYS = 14


def fmt_date(d):
    return datetime.strptime(d, "%Y-%m-%d").strftime("%B %-d, %Y")


def fmt_tl_date(d):
    """Timeline dates may be a full date, a month (YYYY-MM) or a year (YYYY) when sources give no day."""
    if len(d) == 4:
        return d
    if len(d) == 7:
        return datetime.strptime(d, "%Y-%m").strftime("%B %Y")
    return fmt_date(d)


def fmt_month(d):
    return datetime.strptime(d, "%Y-%m-%d").strftime("%b %Y")


def is_new(item):
    added = item.get("dateAdded")
    return bool(added) and (datetime.utcnow() - datetime.strptime(added, "%Y-%m-%d")).days <= NEW_DAYS


def product_url(item):
    return f"{SITE_URL}dead/{item.get('slug') or slugify(item['name'])}/"


def _git(*args, timeout=30):
    try:
        return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, timeout=timeout).stdout
    except Exception:
        return ""


def git_dirty(paths):
    return bool(_git("status", "--porcelain", "--", *paths).strip())


_ENTRY_MOD = None


def entry_lastmod_map():
    """Real last-modified date per graveyard entry: newest commit in which that entry's dict changed.
    (git log -S only sees add/remove, so it missed every in-place edit.)"""
    global _ENTRY_MOD
    if _ENTRY_MOD is not None:
        return _ENTRY_MOD
    today = datetime.utcnow().strftime("%Y-%m-%d")
    snaps = []
    for line in _git("log", "--format=%H %cs", "--", "graveyard.json").splitlines():
        sha, date = line.split()
        try:
            snaps.append((date, {e["name"]: e for e in json.loads(_git("show", f"{sha}:graveyard.json"))}))
        except Exception:
            continue
    out = {}
    try:
        work = {e["name"]: e for e in json.loads((ROOT / "graveyard.json").read_text())}
    except Exception:
        work = {}
    for name, cur in work.items():
        if not snaps or snaps[0][1].get(name) != cur:
            out[name] = today          # changed in the working tree (or no history)
            continue
        mod = snaps[0][0]
        for j in range(len(snaps)):
            mod = snaps[j][0]
            if j + 1 >= len(snaps):
                break
            prev = snaps[j + 1][1].get(name)
            if prev is None or prev != cur:
                break
        out[name] = mod
    _ENTRY_MOD = out
    return out


def lm(paths):
    """Content last-modified for a page: today if its inputs are dirty, else their last commit date."""
    if git_dirty(paths):
        return datetime.utcnow().strftime("%Y-%m-%d")
    out = _git("log", "-1", "--format=%cs", "--", *paths).strip()
    return out or datetime.utcnow().strftime("%Y-%m-%d")


PERSON_ID = SITE_URL + "about/#patrik-rojan"
# Full node, not a bare {"@id"} reference: Google's Dataset validator only resolves @id within the same page's
# graph, so sub-pages that referenced the Person defined on /about/ were flagged "Invalid object type for creator".
PERSON_REF = {"@type": "Person", "@id": PERSON_ID, "name": "Patrik Rojan", "url": SITE_URL + "about/",
              "sameAs": ["https://www.linkedin.com/in/patrik-rojan/"]}


def newsletter_form(uid, action="subscribe", label=None):
    """The signup form (or, with action="unsubscribe", the leave-the-list form). One field; the hidden one is a bot trap."""
    if not NEWSLETTER_ENDPOINT:
        return ""
    leave = action == "unsubscribe"
    label = label or ("Email address to remove" if leave else "Get the weekly summary by email")
    note = "" if leave else f'<p class="nl-note">{NEWSLETTER_CONSENT} <a href="/privacy/">Privacy</a>.</p>'
    return (f'<form class="nl-form" data-nl="{action}" data-clarity-mask="True" novalidate><label class="nl-label" for="nl-{uid}">{label}</label>'
            f'<div class="nl-row"><input type="email" id="nl-{uid}" name="email" autocomplete="email" inputmode="email" placeholder="you@example.com" required>'
            '<input type="text" name="website" class="nl-hp" tabindex="-1" autocomplete="off" aria-hidden="true">'
            f'<button type="submit" class="nl-btn">{"Remove me" if leave else "Subscribe"}</button></div>'
            f'{note}<p class="nl-msg" role="status"></p></form>')


def newsletter_top():
    """The signup form near the top of the main pages ({{NL_TOP}} in templates)."""
    form = newsletter_form("top")
    return f'<div class="nl-top">{form}</div>' if form else ""


def footer_links(active=None):
    """The site footer's body: wordmark, one line about the site, and the links grouped in four columns."""
    n = len(json.loads((ROOT / "graveyard.json").read_text()))
    cols = [("Graveyard", [("/", "The AI graveyard"), ("/dead/", f"All {n} tombstones A-Z"), ("/killed-by/", "By killer"),
                           ("/coming-soon/", "Upcoming AI shutdowns"), ("/migrate/", "What to migrate to"), ("/funding/", "Failed AI startups"), ("/report/2026/", "State of AI Shutdowns 2026"), ("/guides/", "Guides &amp; analysis"), ("/play/", "Play: which lived longer?")]),
            ("Jobs", [("/layoffs/", "AI layoffs tracker"), ("/jobs/", "Jobs replaced by AI"), ("/will-ai-take-my-job/", "Will AI take my job?")]),
            ("Data", ([("/newsletter/", "Weekly newsletter")] if NEWSLETTER_ENDPOINT else [])
                     + [("/embed/", "Embed &amp; share"), ("/api/", "JSON API"), ("/feed.xml", "RSS"), ("/deprecations.ics", "Shutdown calendar (.ics)")]),
            ("About", [("/about/", "About &amp; methodology"), ("/about/#corrections", "Submit a correction"), ("/privacy/", "Privacy policy")] + ([(KOFI_URL, "Support on Ko-fi")] if KOFI_URL else []))]
    brand = ('<div class="footer-brand"><a class="footer-logo" href="/">Killed by <span>AI</span></a>'
             '<p>Every dead AI tool, model and startup, dated and sourced.</p></div>')
    form = "" if active == "/newsletter/" else newsletter_form("footer")   # the newsletter page has its own form
    out = [f'<div class="footer-top">{brand}{form}</div>' if form else brand, '<div class="footer-cols">']
    for title, links in cols:
        ext = ' rel="noopener"'   # off-site links (Ko-fi)
        items = "".join(f'<li><a href="{h}"{ext if h.startswith("http") else ""}>{t}</a></li>' for h, t in links)
        out.append(f'<nav class="footer-col" aria-label="{title}"><p class="footer-h">{title}</p><ul>{items}</ul></nav>')
    out.append("</div>")
    return "".join(out)


NAV_LINKS = [("/", "Graveyard"), ("/report/2026/", "2026 report"), ("/play/", "Play"), ("/layoffs/", "AI layoffs"), ("/funding/", "Funding"), ("/coming-soon/", "Dying soon"),
             ("/will-ai-take-my-job/", "Will AI take my job?"), ("/embed/", "Embed &amp; share")]


def site_nav(active, page_path=None):
    """Top nav links with the section `active` highlighted; aria-current="page" only on the section's own URL."""
    out = []
    for h, t in NAV_LINKS:
        if h == active:
            out.append(f'<a href="{h}" class="site-nav-item active" aria-current="{"page" if page_path == h else "true"}">{t}</a>')
        else:
            out.append(f'<a href="{h}" class="site-nav-item">{t}</a>')
    return "".join(out)


# ---------- Head block every page shares: {{SITE_HEAD}} in templates, <!--SITE_HEAD--> markers in hand-written pages ----------
# Each rule is a progressive enhancement: a browser without the feature skips it and renders the page as before.
#  - color-scheme: the site is dark only, so scrollbars, select menus and search-field buttons are drawn dark too
#  - text-wrap: even line lengths in headings, no one-word last lines in paragraphs
#  - @view-transition: cross-fade between pages, only for visitors who have not asked for reduced motion
#  - phone nav: starts scrolled to the current section, and its edge fades show only where more links are hidden
#    (templates keep their static right-edge fade for browsers without scroll-driven animations or with reduced motion)
#  - speculation rules: prefetch (never prerender, so no script or analytics runs) a same-site page on hover or touch;
#    URLs with a query string (?r=, ?job=, ?q=...), data files, downloads and nofollow links are left alone
SITE_HEAD = r"""<meta name="color-scheme" content="dark light">
    <script type="text/javascript">
        (function(c,l,a,r,i,t,y){
            c[a]=c[a]||function(){(c[a].q=c[a].q||[]).push(arguments)};
            function go(){t=l.createElement(r);t.async=1;t.src="https://www.clarity.ms/tag/"+i;
            y=l.getElementsByTagName(r)[0];y.parentNode.insertBefore(t,y)}
            function idle(){(c.requestIdleCallback||function(f){setTimeout(f,1500)})(go,{timeout:4000})}
            if(l.readyState==="complete")idle();else c.addEventListener("load",idle);
        })(window, document, "clarity", "script", "zmpdib89a2");
    </script>
    __ADSENSE__
    <style>
        :root{color-scheme:dark;--bg:#09090b;--bg-card:#111113;--border:#26262a;--line:#3f3f46;--mark:#3f3f46;--mark-hover:#71717a;--text:#f4f4f5;--text-muted:#a1a1aa;--text-dim:#8f8f99;--red:#ef4444;--red-text:#f87171;--radius:6px;--gutter:1.5rem;--sans:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,"Helvetica Neue",Arial,sans-serif;--serif:"Iowan Old Style","Palatino Linotype",Palatino,"Book Antiqua",Georgia,serif;--mono:ui-monospace,"SF Mono","Cascadia Code",Menlo,Consolas,monospace;--orange:#f97316;--amber:#f59e0b;--yellow:#eab308;--green:#22c55e;--warn:#fb923c;--good:#4ade80;--hover-line:#7f1d1d;--on-acc:#09090b}
        :root[data-theme="light"]{color-scheme:light;--bg:#fafaf9;--bg-card:#f4f4f5;--border:#e4e4e7;--line:#a1a1aa;--mark:#d4d4d8;--mark-hover:#a1a1aa;--text:#18181b;--text-muted:#52525b;--text-dim:#6b6b74;--red:#dc2626;--red-text:#b91c1c;--orange:#c2410c;--amber:#b45309;--yellow:#a16207;--green:#15803d;--warn:#c2410c;--good:#15803d;--hover-line:#fca5a5;--on-acc:#fff}
        @media(max-width:600px){:root{--gutter:1rem}}
        body{font-family:var(--sans);line-height:1.55;font-variant-numeric:tabular-nums}
        input,select,button,textarea{font-family:inherit}
        h1,h2,h3{text-wrap:balance}
        p{text-wrap:pretty}
        :focus-visible{outline:2px solid var(--red-text);outline-offset:2px}
        .site-nav{display:flex;justify-content:flex-start;gap:0 1.5rem;width:calc(100% - 2*var(--gutter));max-width:calc(var(--wrap,1120px) - 2*var(--gutter));margin:0 auto;padding:0;background:none;border:0;box-shadow:inset 0 -1px 0 var(--border);overflow-x:auto;scrollbar-width:none}
        .site-nav::-webkit-scrollbar{display:none}
        .site-nav-item{flex:none;display:inline-flex;align-items:center;min-height:48px;padding:0;background:none;border-radius:0;color:var(--text-muted);font-size:.9375rem;font-weight:400;text-decoration:none;white-space:nowrap}
        .site-nav-item:hover{color:var(--text);background:none}
        .site-nav-item.active{color:var(--text);background:none;text-decoration:none;box-shadow:inset 0 -2px 0 var(--acc,var(--red))}
        .sr-only{position:absolute;width:1px;height:1px;padding:0;margin:-1px;overflow:hidden;clip:rect(0,0,0,0);white-space:nowrap;border:0}
        .skip-link{position:absolute;left:.5rem;top:.5rem;z-index:100;transform:translateY(-200%);padding:.5rem .875rem;background:var(--text);color:var(--bg);border-radius:var(--radius);font-weight:600;text-decoration:none}
        .skip-link:focus{transform:none}
        .faq-section{margin-top:3.5rem}
        .faq-title{margin-bottom:.875rem;font-family:var(--serif);font-size:1.375rem;font-weight:700;line-height:1.25}
        .faq-item{max-width:48rem;border-top:1px solid var(--border)}
        .faq-item:last-of-type{border-bottom:1px solid var(--border)}
        .faq-item summary{display:flex;align-items:center;justify-content:space-between;gap:1rem;min-height:48px;padding:.625rem 0;font-weight:600;cursor:pointer;list-style:none}
        .faq-item summary::-webkit-details-marker{display:none}
        .faq-item summary h3{display:inline;margin:0;font:inherit}
        .faq-item summary::after{content:"+" / "";flex:none;font-size:1.25rem;font-weight:400;color:var(--text-dim)}
        .faq-item[open] summary::after{content:"\2212" / "";color:var(--acc,var(--red-text))}
        .faq-answer{padding-bottom:1rem}
        .faq-answer p{margin:0;color:var(--text-muted);font-size:.9375rem;line-height:1.65}
        .faq-answer a{color:var(--text);text-decoration:underline;text-decoration-color:var(--line);text-decoration-thickness:1px;text-underline-offset:3px}
        .faq-answer a:hover{text-decoration-color:var(--acc,var(--red))}
        .nl-form{max-width:30rem;min-width:0}
        .nl-label{display:block;margin-bottom:.375rem;font-size:.875rem;font-weight:600;color:var(--text)}
        .nl-row{display:flex;gap:.5rem}
        .nl-row input[type=email]{flex:1;width:0;min-width:0;min-height:44px;padding:0 .75rem;background:transparent;border:1px solid var(--border);border-radius:var(--radius);color:var(--text);font:inherit;font-size:1rem}
        .nl-row input[type=email]:hover{border-color:var(--line)}
        .nl-row input[type=email]::placeholder{color:var(--text-dim)}
        .nl-hp{position:absolute;left:-9999px;width:1px;height:1px;opacity:0}
        .nl-btn{flex:none;min-height:44px;padding:0 1rem;background:var(--acc,var(--red));border:1px solid var(--acc,var(--red));border-radius:var(--radius);color:var(--on-acc);font:inherit;font-size:.9375rem;font-weight:600;cursor:pointer}
        .nl-btn:hover{filter:brightness(1.08)}
        .nl-btn[disabled]{opacity:.6;cursor:default}
        .nl-form[data-nl="unsubscribe"] .nl-btn{background:none;border-color:var(--border);color:var(--text)}
        .nl-note{margin-top:.375rem;font-size:.8125rem;color:var(--text-dim)}
        .nl-note a{color:inherit;text-decoration:underline;text-decoration-color:var(--line);text-underline-offset:3px}
        .nl-msg{margin-top:.375rem;font-size:.875rem;color:var(--text)}
        .nl-msg:empty{display:none}
        .nl-top{margin-top:1.25rem}
        .site-nav.has-scroll{overflow:visible;gap:0}
        .nav-scroll{flex:1;min-width:0;display:flex;gap:0 1.5rem;overflow-x:auto;scrollbar-width:none}
        .nav-scroll::-webkit-scrollbar{display:none}
        .site-nav .nav-sub{position:relative;margin-left:auto;padding:0 .625rem 0 .875rem;background:var(--bg);color:var(--red-text);font-weight:600;box-shadow:inset 0 -1px 0 var(--border),-10px 0 8px -4px var(--bg)}
        .site-nav .nav-sub:hover{color:var(--text);background:var(--bg)}
        .site-nav .nav-sub[aria-current]{box-shadow:inset 0 -2px 0 var(--red)}
        .nav-sub + .theme-toggle{margin-left:0;box-shadow:inset 0 -1px 0 var(--border)}
        .footer-top{display:flex;flex-wrap:wrap;justify-content:space-between;align-items:flex-start;gap:1.25rem 2.5rem;margin-bottom:1.75rem}
        .footer-top .footer-brand{flex:1 1 16rem;margin-bottom:0}
        .footer-top .nl-form{flex:1 1 18rem;min-width:0}
        .site-footer{margin-top:3rem;padding-bottom:2.5rem;font-size:.875rem;line-height:1.6;color:var(--text-dim)}
        .site-footer::before{content:"";display:block;margin-bottom:2rem;border-top:1px solid var(--border)}
        .footer-brand{display:flex;flex-wrap:wrap;align-items:baseline;gap:.25rem 1.25rem;margin-bottom:1.75rem}
        .site-footer .footer-logo{font-family:var(--serif);font-size:1.25rem;font-weight:700;color:var(--text);text-decoration:none}
        .footer-logo span{color:var(--red)}
        .footer-cols{display:grid;grid-template-columns:1.3fr 1fr 1.2fr 1.15fr;gap:1.5rem}
        @media(max-width:600px){.footer-cols{grid-template-columns:1fr 1fr}}
        .footer-h{margin:0 0 .375rem;font-size:.8125rem;font-weight:600;color:var(--text)}
        .footer-col ul{list-style:none;margin:0;padding:0}
        .footer-col li{margin:0;padding:0}
        .footer-col a{display:inline-block;padding:.25rem 0;color:var(--text-muted);text-decoration:none}
        .footer-col a:hover{color:var(--text);text-decoration:underline;text-decoration-color:var(--acc,var(--red));text-underline-offset:3px}
        .site-footer .footer-note{margin-top:1.75rem;padding-top:1.25rem;border-top:1px solid var(--border)}
        @media(pointer:coarse){.footer-col a{padding:.5rem 0}}
        @media(prefers-reduced-motion:no-preference){@view-transition{navigation:auto}}
        @media(max-width:600px){
            .site-nav,.nav-scroll{scroll-padding-inline:35vw}
            .site-nav-item.active{scroll-initial-target:nearest}
        }
        .theme-toggle{position:sticky;right:0;flex:none;display:inline-flex;align-items:center;justify-content:center;width:44px;min-height:48px;margin-left:auto;padding:0;background:var(--bg);border:0;box-shadow:inset 0 -1px 0 var(--border),-10px 0 8px -4px var(--bg);color:var(--text-muted);cursor:pointer}
        .theme-toggle:hover{color:var(--text)}
        .theme-toggle:focus-visible{outline-offset:-3px}
        .theme-toggle svg{width:18px;height:18px}
        .back-to-top{position:fixed;right:1rem;bottom:1rem;z-index:50;display:none;align-items:center;justify-content:center;width:44px;height:44px;padding:0;background:var(--bg);border:1px solid var(--border);border-radius:var(--radius);color:var(--text-muted);font:inherit;font-size:1.125rem;line-height:1;cursor:pointer}
        .back-to-top.visible{display:flex}
        .back-to-top:hover{border-color:var(--acc,var(--red));color:var(--text)}
    </style>
    <script>(function(){var d=document.documentElement,K="kbai-theme";try{if(localStorage.getItem(K)==="light")d.dataset.theme="light"}catch(e){}
    function light(){return d.dataset.theme==="light"}
    function meta(){var m=document.querySelector('meta[name="theme-color"]');if(m)m.content=light()?"#fafaf9":"#09090b"}
    addEventListener("DOMContentLoaded",function(){meta();
      var n=document.querySelector(".site-nav");
      if(n){var sc=document.createElement("div");sc.className="nav-scroll";while(n.firstChild)sc.appendChild(n.firstChild);n.appendChild(sc);n.classList.add("has-scroll");
        var b=document.createElement("button");b.type="button";b.className="theme-toggle";
        b.innerHTML='<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="9" fill="none" stroke="currentColor" stroke-width="2"/><path d="M12 3a9 9 0 0 1 0 18z" fill="currentColor"/></svg>';
        var lab=function(){var t=light()?"Switch to dark theme":"Switch to light theme";b.setAttribute("aria-label",t);b.title=t};lab();
        b.addEventListener("click",function(){var l=light();if(l)delete d.dataset.theme;else d.dataset.theme="light";try{localStorage.setItem(K,l?"dark":"light")}catch(e){}lab();meta()});
        n.appendChild(b)}
      if(!document.getElementById("back-to-top")){var t=document.createElement("button");t.type="button";t.id="back-to-top";t.className="back-to-top";t.setAttribute("aria-label","Back to top");t.title="Back to top";t.textContent="\u2191";
        document.body.appendChild(t);
        addEventListener("scroll",function(){t.classList.toggle("visible",scrollY>600)},{passive:true});
        t.addEventListener("click",function(){scrollTo({top:0,behavior:matchMedia("(prefers-reduced-motion: reduce)").matches?"auto":"smooth"});var h=document.querySelector("h1");if(h){h.tabIndex=-1;h.focus({preventScroll:true})}})}
    })})()</script>
    <script>addEventListener("submit",function(e){var f=e.target;if(!f.matches||!f.matches("form[data-nl]"))return;e.preventDefault();
      var m=f.querySelector(".nl-msg"),b=f.querySelector("button"),v=f.email.value.trim(),un=f.dataset.nl==="unsubscribe",KF="__KOFI__";
      if(!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(v)){m.textContent="Please enter a valid email address.";f.email.focus();return}
      b.disabled=true;m.textContent=un?"Removing\u2026":"Subscribing\u2026";
      fetch("__NL_ENDPOINT__"+(un?"newsletter_unsubscribe":"newsletter_subscribe"),{method:"POST",headers:{"Content-Type":"application/json",apikey:"__NL_KEY__"},body:JSON.stringify(un?{p_email:v}:{p_email:v,p_source:location.pathname,p_website:f.website.value})})
        .then(function(r){return r.json().then(function(j){if(!r.ok||!j.ok)throw new Error(j.error||r.status);return j})})
        .then(function(){m.textContent=un?"Done. That address is off the list.":"You are on the list. The first weekly issue is on its way soon.";if(!un&&KF){var a=document.createElement("a");a.href=KF;a.rel="noopener";a.target="_blank";a.textContent="Buy the graveyard a coffee";m.appendChild(document.createTextNode(" Like the site? "));m.appendChild(a);m.appendChild(document.createTextNode("."))}f.email.value="";if(!un){if(window.gtag)gtag("event","newsletter_signup",{page_path:location.pathname,form:f.email.id})}})
        .catch(function(){m.textContent="That did not go through. Please try again in a minute."})
        .finally(function(){b.disabled=false})})</script>
    <script>if("__NL_ENDPOINT__")addEventListener("DOMContentLoaded",function(){
      // Subscribe item in the menu: a plain link to the newsletter page
      var n=document.querySelector(".site-nav");if(!n)return;
      var a=document.createElement("a");a.href="/newsletter/";a.className="site-nav-item nav-sub";a.textContent="Subscribe";
      if(location.pathname==="/newsletter/")a.setAttribute("aria-current","page");
      n.insertBefore(a,n.querySelector(".theme-toggle"))})</script>
    <script>if(!CSS.supports("scroll-initial-target","nearest"))addEventListener("DOMContentLoaded",function(){var n=document.querySelector(".nav-scroll")||document.querySelector(".site-nav"),a=n&&n.querySelector(".active");if(a)n.scrollLeft=a.offsetLeft-n.offsetLeft-(n.clientWidth-a.offsetWidth)/2})</script>
    <script type="speculationrules">{"prefetch":[{"where":{"and":[{"href_matches":"/*"},{"not":{"href_matches":"/*\\?(.+)"}},{"not":{"href_matches":"/*.*"}},{"not":{"selector_matches":"[download],[rel~=nofollow],[target=_blank],[aria-current=page]"}}]},"eagerness":"moderate"}]}</script>""".replace("__NL_ENDPOINT__", NEWSLETTER_ENDPOINT).replace("__NL_KEY__", NEWSLETTER_KEY).replace("__KOFI__", KOFI_URL).replace("__ADSENSE__", f'<script async src="https://pagead2.googlesyndication.com/pagead/js/adsbygoogle.js?client={ADSENSE_CLIENT}" crossorigin="anonymous"></script>' if ADSENSE_CLIENT else "")


def faq_section(items, title="Frequently asked questions"):
    """A visible FAQ in the homepage's markup. `items` is [(question, answer)]; an answer may contain links."""
    qa = "".join(f'<details class="faq-item"><summary><h3>{esc(q)}</h3></summary><div class="faq-answer"><p>{a}</p></div></details>' for q, a in items)
    return f'<section class="faq-section" aria-labelledby="faq-title"><h2 class="faq-title" id="faq-title">{esc(title)}</h2>{qa}</section>'


def faq_jsonld(items):
    """FAQPage for exactly the questions faq_section() shows (the answer text is the visible answer without its links)."""
    text = lambda a: html.unescape(re.sub(r"<[^>]+>", "", a))
    return json.dumps({"@context": "https://schema.org", "@type": "FAQPage", "mainEntity": [
        {"@type": "Question", "name": q, "acceptedAnswer": {"@type": "Answer", "text": text(a)}} for q, a in items]}, indent=2, ensure_ascii=False)


EMBED_FAQ = [
    ("Is it free to embed these charts and widgets?",
     "Yes. The graphics, widgets and badges are free to embed, for commercial and non-commercial use. "
     "The one condition is a link back to killedbyai.net, which the embed code already includes."),
    ("Do the embedded graphics update on their own?",
     "Yes. An embedded image or widget loads from this site, so it shows the current numbers after every data update. "
     "A downloaded PNG is a snapshot of the day you saved it."),
    ("Which sizes and themes are available?",
     "Charts and counters are 1200x630 images in a dark and a light theme, as SVG or PNG. "
     "The live widgets are iframes with a fixed height that fill their column up to 520 pixels wide."),
    ("Can I use the raw data instead?",
     'Yes. The same numbers are served as static JSON, with no key and no rate limit. The <a href="/api/">API page</a> lists the files and their fields.'),
]


def crumb_items(url, label, *parents):
    """Breadcrumb <li>s that follow the home link: (label, href) for each parent, then the page itself as the current item."""
    here = "/" + url[len(SITE_URL):]
    return ("".join(f'<li><a href="{h}">{esc(t)}</a></li>' for t, h in parents)
            + f'<li><a href="{here}" aria-current="page">{esc(label)}</a></li>')


def read_template(name):
    """A page template with the shared head block filled in."""
    return (ROOT / name).read_text().replace("{{SITE_HEAD}}", SITE_HEAD).replace("{{NL_TOP}}", newsletter_top())


# killedBy values that are causes, not companies: how to say "killed by X" in running text (None = it died on its own).
KILLER_PROSE = {"Itself": None, "Market": "the market", "Reality": "reality", "Inference Bills": "inference bills",
                "Its Own Founder": "its own founder", "Its Own Parent Company": "its own parent company", "Big Tech": "Big Tech",
                "AI Coding Agents": "AI coding agents", "Foundation Models": "foundation models"}


def killed_by_clause(killer):
    """'it was killed by OpenAI' / 'it was killed by the market' / 'it collapsed on its own'."""
    if killer in KILLER_PROSE and KILLER_PROSE[killer] is None:
        return "it collapsed on its own"
    return f"it was killed by {KILLER_PROSE.get(killer, killer)}"


def killer_label(killer):
    """Heading form: 'Killed by OpenAI', 'Killed by the market', 'Killed by itself'."""
    if killer in KILLER_PROSE:
        return f"Killed by {KILLER_PROSE[killer] or 'itself'}"
    return f"Killed by {killer}"


WEBSITE_REF = {"@type": "WebSite", "@id": SITE_URL + "#website", "name": "Killed by AI", "url": SITE_URL}
ORG_REF = {"@type": "Organization", "@id": SITE_URL + "#org", "name": "Killed by AI", "url": SITE_URL}


def webpage_node(url, name, desc, modified, extra=None):
    node = {"@type": "WebPage", "@id": url, "url": url, "name": name, "description": desc,
            "isPartOf": WEBSITE_REF, "dateModified": modified}
    if extra:
        node.update(extra)
    return node


def killer_slug(name):
    return slugify(name)


def git_lastmod(paths, needle=None):
    """Last commit date touching these paths (optionally filtered to commits containing `needle`)."""
    try:
        cmd = ["git", "log", "-1", "--format=%cs"]
        if needle:
            cmd += ["-S", needle]
        cmd += ["--", *paths]
        out = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, timeout=15).stdout.strip()
        return out or None
    except Exception:
        return None


def is_revived(item):
    cause = item.get("causeOfDeath", "").lower()
    return "reversed" in cause or "revived" in cause


def product_title(item):
    name, dt, mon, yr = item["name"], item.get("deathType"), fmt_month(item["dateClose"]), item["dateClose"][:4]
    has_r = bool(item.get("replacement"))   # only promise "what replaced it" when the page has that section
    verb = {"model-upgrade": "retired", "hardware-failed": "discontinued", "acqui-hired": "acquired"}.get(dt, "shut down")
    if is_revived(item):
        cands = [f"Is {name} dead? No, shutdown reversed ({yr})", f"{name}: shutdown reversed ({yr})", f"{name} revived ({yr})"]
    else:
        cands = {
            "model-upgrade": ([f"{name} deprecated: retirement date and replacement"] if has_r else []) + [f"{name} deprecated ({mon})", f"{name} retired {mon}"],
            "feature-removed": ([f"{name} removed: what happened and what replaced it"] if has_r else []) + [f"{name} removed ({mon})", f"{name} shut down {mon}"],
            "startup-failed": [f"What happened to {name}? ({yr})", f"{name} shut down ({yr})"],
            "acqui-hired": [f"What happened to {name}? (acqui-hired {yr})", f"What happened to {name}? ({yr})", f"{name} acquired ({yr})"],
            "hardware-failed": [f"{name} discontinued: what happened", f"{name} discontinued ({mon})"],
        }.get(dt, [f"Is {name} dead? Shut down {mon} | Killed by AI", f"Is {name} dead? Shut down {mon}", f"{name} shut down {mon}"])
    # Shorter fallbacks that keep every word and date whole; never slice mid-word or mid-date ("retired Oct 20").
    cands += [f"{name} {verb} {yr}", f"{name} ({yr})", name]
    for t in cands:
        if len(t) <= 60:
            return t
    return name[:59].rsplit(" ", 1)[0].rstrip(" ,&-:(") + "…"


TYPE_PLURAL = {"app": "apps", "model": "models", "service": "services", "startup": "startups", "hardware": "hardware devices"}


def _ordinal(n):
    return f"{n}{'th' if 10 <= n % 100 <= 20 else {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th')}"


def context_section(item, ordered, killer_counts):
    """'X in context': where this death sits in the whole graveyard (lifespan rank, its type, its cause, its killer,
    what else died that month). Every figure is computed from the data, so each tombstone gets its own numbers."""
    import statistics
    life = lambda o: days_between(o["dateOpen"], o["dateClose"])
    name, days, n = item["name"], life(item), len(ordered)
    med = lambda xs: int(statistics.median(xs))
    paras = []
    shorter = sum(1 for o in ordered if o is not item and life(o) < days)
    pct = round(100 * shorter / max(n - 1, 1))
    verb = "was online for" if is_revived(item) else "lived"
    paras.append(f"{esc(name)} {verb} {format_lifespan_long(days)}. The median tombstone in this graveyard lasted "
                 f"{format_lifespan_long(med([life(o) for o in ordered]))}, so {esc(name)} outlived {pct}% of the {n} AI products recorded here.")
    same_type = [o for o in ordered if o["type"] == item["type"]]
    if len(same_type) >= 3:
        rank = 1 + sum(1 for o in same_type if life(o) > days)
        plural = TYPE_PLURAL.get(item["type"], item["type"] + "s")
        paras.append(f"Among the {len(same_type)} {plural} in the graveyard, the median lifespan is {format_lifespan_long(med([life(o) for o in same_type]))}. "
                     f"Ranked by how long they lasted, {esc(name)} comes {_ordinal(rank)} of {len(same_type)}.")
    cause = item["causeOfDeath"]
    same_cause = [o for o in ordered if o["causeOfDeath"] == cause]
    if len(same_cause) >= 2:
        causes = {}
        for o in ordered:
            causes[o["causeOfDeath"]] = causes.get(o["causeOfDeath"], 0) + 1
        crank = 1 + sum(1 for c, k in causes.items() if k > len(same_cause))
        where = "the most common cause of death on the site" if crank == 1 else f"the {_ordinal(crank)} most common cause of death on the site"
        others = sorted((o for o in same_cause if o is not item), key=lambda o: o["dateClose"], reverse=True)[:3]
        links = ", ".join(f'<a href="{product_url(o)}">{esc(o["name"])}</a>' for o in others)
        paras.append(f"{esc(sc_label(cause))} accounts for {len(same_cause)} deaths, {where}. Products that died this way lasted "
                     f"{format_lifespan_long(med([life(o) for o in same_cause]))} on median. Others that went the same way: {links}.")
    killer = item["killedBy"]
    kills = sorted((o for o in ordered if o["killedBy"] == killer), key=lambda o: (o["dateClose"], o["name"]))
    if len(kills) >= 3:
        k_idx = 1 + kills.index(item)
        who = esc(killer_label(killer)) if killer in KILLER_PROSE else esc(killer)
        lead = (f"{who} accounts for {len(kills)} tombstones" if killer in KILLER_PROSE
                else f"{esc(killer)} is behind {len(kills)} of the deaths recorded here")
        paras.append(f"{lead}. By shutdown date {esc(name)} was the {_ordinal(k_idx)}, and the median product on that list lasted "
                     f"{format_lifespan_long(med([life(o) for o in kills]))}.")
    month = item["dateClose"][:7]
    same_month = [o for o in ordered if o is not item and o["dateClose"][:7] == month]
    if same_month:
        shown = sorted(same_month, key=lambda o: o["dateClose"])[:5]
        links = ", ".join(f'<a href="{product_url(o)}">{esc(o["name"])}</a>' for o in shown)
        extra = f" and {len(same_month) - len(shown)} more" if len(same_month) > len(shown) else ""
        paras.append(f"Also shut down in {datetime.strptime(item['dateClose'], '%Y-%m-%d').strftime('%B %Y')}: {links}{extra}.")
    else:
        paras.append(f"No other AI product in the graveyard died in {datetime.strptime(item['dateClose'], '%Y-%m-%d').strftime('%B %Y')}.")
    body = "".join(f"<p>{p}</p>" for p in paras)
    return (f'<section class="sec ctx"><h2>{esc(name)} in context</h2>{body}'
            f'<p class="ctx-note">Figures are computed from all {n} tombstones and update as entries are added. '
            f'See <a href="/guides/why-ai-products-die/">why AI products die</a> for the patterns across the whole graveyard.</p></section>')


def render_product(item, ordered, idx, tpl, total, killer_counts):
    name = item["name"]; slug = item.get("slug") or slugify(name); url = product_url(item)
    days = days_between(item["dateOpen"], item["dateClose"]); lifespan = format_lifespan(days)
    seo = item.get("seo") or {}
    title = seo.get("title") or product_title(item)
    h1 = seo.get("h1") or name
    h1_sub = f'<p class="h1sub">{esc(name)}</p>' if seo.get("h1") else ""
    sentences = re.split(r"(?<=[.!?])\s+", item["description"].strip())
    first = sentences[0]
    dlabel = DEATH_LABEL.get(item.get("deathType"), "Killed")
    revived = is_revived(item)
    if revived:
        auto_meta = f"{name}: killed on {fmt_date(item['dateClose'])}, then the decision was reversed. {first}"
    else:
        clause = killed_by_clause(item["killedBy"])
        auto_meta = f"{name} was shut down on {fmt_date(item['dateClose'])} after {format_lifespan_long(days)}; {clause}. {first}"
    meta = seo.get("description") or auto_meta
    if len(meta) > 155:
        meta = meta[:152].rsplit(" ", 1)[0] + "…"
    verdict = "Dead, then revived" if revived else "Dead"
    subtitle = f"{dlabel} · {sc_label(item['causeOfDeath'])} · shut down {fmt_date(item['dateClose'])}"
    ks = killer_slug(item["killedBy"])
    has_killer_page = killer_counts.get(item["killedBy"], 0) >= 2
    killer_html = f'<a href="/killed-by/{ks}/">{esc(item["killedBy"])}</a>' if has_killer_page else esc(item["killedBy"])
    collateral = f'<p class="collateral"><strong>Collateral damage:</strong> {esc(item["collateral"])}</p>' if item.get("collateral") else ""
    source = f'<a class="btn" href="{esc(item["link"])}" target="_blank" rel="noopener">Source ↗</a>' if item.get("link") else ""
    # The answer states the verdict and the facts; it does not re-print the description the reader just saw.
    if revived:
        tail = (" The timeline above records the outage." if item.get("timeline")
                else " Details and the source are above." if item.get("link") else "")
        cause = lc_label(re.sub(r"\s*\((?:reversed|revived)\)", "", item["causeOfDeath"], flags=re.I))
        answer = (f"Not right now. {name} was killed on {fmt_date(item['dateClose'])} "
                  f"({cause}), but that decision was later reversed.{tail}")
    else:
        answer = (f"Yes. {name} was shut down on {fmt_date(item['dateClose'])}, {format_lifespan_long(days)} after its launch on {fmt_date(item['dateOpen'])}. "
                  f"The cause of death was {lc_label(item['causeOfDeath'])}; {killed_by_clause(item['killedBy'])}. "
                  f"Classification: {dlabel.lower()}." + (" Details and the source are above." if item.get("link") else ""))
    # optional long-form sections
    sections = []
    if item.get("timeline"):
        rows = "".join(f'<li><time datetime="{esc(t["date"])}">{fmt_tl_date(t["date"])}</time><p>{esc(t["text"])}</p></li>' for t in item["timeline"])
        sections.append(f'<section class="sec"><h2>Timeline</h2><ol class="timeline">{rows}</ol></section>')
    if item.get("replacement"):
        sections.append(f'<section class="sec"><h2>What replaced {esc(name)}</h2><p>{esc(item["replacement"])}</p></section>')
    if item.get("aftermath"):
        sections.append(f'<section class="sec"><h2>Aftermath</h2><p>{esc(item["aftermath"])}</p></section>')
    sections.append(context_section(item, ordered, killer_counts))
    faq_items = [{"q": f"Is {name} dead?", "a": answer}] if not item.get("faq") else list(item["faq"])
    faq_html = "".join(f'<details class="faq-item"><summary><h3>{esc(q["q"])}</h3></summary><div class="faq-answer"><p>{esc(q["a"])}</p></div></details>' for q in faq_items)
    related = [o for o in ordered if o is not item and o["killedBy"] == item["killedBy"]]
    related = sorted(related, key=lambda o: o["dateClose"], reverse=True)[:4]
    related_html = ""
    if related:
        rows = "".join(f'<a class="rel" href="{product_url(o)}"><b>{esc(o["name"])}</b><span>{o["dateClose"][:4]}</span></a>' for o in related)
        more = f'<a class="more" href="/killed-by/{ks}/">All {killer_counts[item["killedBy"]]} →</a>' if has_killer_page else ""
        related_html = (f'<section class="sec"><div class="sec-head"><h2>Also {esc(killer_label(item["killedBy"]).replace("Killed", "killed", 1))}</h2>{more}</div>'
                        f'<div class="related">{rows}</div></section>')
    prev_ = ordered[idx - 1] if idx > 0 else None
    next_ = ordered[idx + 1] if idx + 1 < len(ordered) else None
    pn = ""
    if prev_: pn += f'<a class="prev" href="{product_url(prev_)}"><small>← Died before</small><span>{esc(prev_["name"])}</span></a>'
    if next_: pn += f'<a class="next" href="{product_url(next_)}"><small>Died after →</small><span>{esc(next_["name"])}</span></a>'
    pn_html = f'<nav class="prevnext" aria-label="Chronological">{pn}</nav>' if pn else ""
    modified = entry_lastmod_map().get(name) or item.get("dateAdded") or item["dateClose"]
    jsonld = {"@context": "https://schema.org", "@graph": [
        {"@type": "BreadcrumbList", "itemListElement": [
            {"@type": "ListItem", "position": 1, "name": "Killed by AI", "item": SITE_URL},
            {"@type": "ListItem", "position": 2, "name": "All tombstones", "item": SITE_URL + "dead/"},
            {"@type": "ListItem", "position": 3, "name": name, "item": url}]},
        webpage_node(url, title, meta, modified, {
            "datePublished": item.get("dateAdded", item["dateClose"]), "author": PERSON_REF,
            "about": {"@type": "Thing", "name": name, "description": item["description"],
                      "additionalProperty": [
                          {"@type": "PropertyValue", "name": "Launched", "value": item["dateOpen"]},
                          {"@type": "PropertyValue", "name": "Discontinued", "value": item["dateClose"]},
                          {"@type": "PropertyValue", "name": "Cause of death", "value": item["causeOfDeath"]},
                          {"@type": "PropertyValue", "name": "Killed by", "value": item["killedBy"]}]},
            **({"citation": item["link"]} if item.get("link") else {})}),
        {"@type": "FAQPage", "mainEntity": [{"@type": "Question", "name": q["q"], "acceptedAnswer": {"@type": "Answer", "text": q["a"]}} for q in faq_items]}]}
    out = tpl
    for k, v in {
        "{{TITLE}}": esc(title), "{{OG_TITLE}}": esc(f"{h1} | Killed by AI" if h1 != name else f"{name} | Killed by AI"), "{{META_DESC}}": esc(meta), "{{URL}}": url, "{{SLUG}}": slug,
        "{{NAME}}": esc(name), "{{H1}}": esc(h1), "{{H1_SUB}}": h1_sub, "{{NAME_URL}}": esc(quote_plus(name)), "{{VERDICT}}": verdict, "{{SUBTITLE}}": esc(subtitle),
        "{{NAV}}": site_nav("/"),
        "{{DATE_OPEN}}": item["dateOpen"], "{{DATE_OPEN_FMT}}": fmt_date(item["dateOpen"]),
        "{{DATE_CLOSE}}": item["dateClose"], "{{DATE_CLOSE_FMT}}": fmt_date(item["dateClose"]),
        "{{LIFESPAN}}": lifespan, "{{CAUSE}}": esc(sc_label(item["causeOfDeath"])), "{{KILLER_HTML}}": killer_html,
        "{{TYPE_LABEL}}": TYPE_LABEL.get(item["type"], item["type"]), "{{DESCRIPTION}}": esc(item["description"]),
        "{{COLLATERAL_HTML}}": collateral, "{{SOURCE_HTML}}": source, "{{SECTIONS_HTML}}": "".join(sections), "{{FAQ_HTML}}": faq_html,
        "{{RELATED_HTML}}": related_html, "{{PREV_NEXT_HTML}}": pn_html, "{{COUNT}}": str(total), "{{MODIFIED}}": modified, "{{MODIFIED_FMT}}": fmt_date(modified),
        "{{FOOTER_LINKS}}": footer_links(), "{{JSONLD}}": json.dumps(jsonld, indent=2, ensure_ascii=False),
    }.items():
        out = out.replace(k, v)
    return out


def _killer_stats(items):
    """One or two sentences of figures for a killer page: median lifespan of its kills and the commonest cause."""
    import statistics
    from collections import Counter as _C
    lives = [days_between(i["dateOpen"], i["dateClose"]) for i in items]
    longest = max(items, key=lambda i: days_between(i["dateOpen"], i["dateClose"]))
    shortest = min(items, key=lambda i: days_between(i["dateOpen"], i["dateClose"]))
    out = (f"The median product on this list lasted {format_lifespan_long(int(statistics.median(lives)))}; "
           f"the longest-lived was {longest['name']} ({format_lifespan_long(days_between(longest['dateOpen'], longest['dateClose']))}) "
           f"and the shortest-lived {shortest['name']} ({format_lifespan_long(days_between(shortest['dateOpen'], shortest['dateClose']))}). ")
    cause, k = _C(i["causeOfDeath"] for i in items).most_common(1)[0]
    if k >= 2:
        out += f"The most common cause of death is {lc_label(cause)} ({k} of {len(items)}). "
    return out


def render_killer_page(killer, items, tpl, total):
    slug = killer_slug(killer); url = f"{SITE_URL}killed-by/{slug}/"
    items = sorted(items, key=lambda i: i["dateClose"], reverse=True)
    n = len(items)
    label = killer_label(killer)   # "Killed by OpenAI" / "Killed by the market" / "Killed by itself"
    if killer in KILLER_PROSE:     # a cause, not a company: no "Itself has shut down…" copy
        title = f"Self-inflicted: {n} AI products that killed themselves" if KILLER_PROSE[killer] is None else f"{label}: {n} AI products"
        who = "collapsed on their own, with no outside killer" if KILLER_PROSE[killer] is None else f"were {label[0].lower() + label[1:]}"
        lead = f"{n} AI products tracked here {who}"
        meta_lead = f"Every AI product that {'collapsed on its own' if KILLER_PROSE[killer] is None else 'was ' + label[0].lower() + label[1:]}"
    else:
        title = f"Killed by {killer}: {n} AI products {killer} shut down"
        if len(title) > 60:
            title = f"Killed by {killer}: {n} AI products"
        lead = f"{killer} has shut down {n} AI products tracked here"
        meta_lead = f"AI products {killer} killed"
    if len(title) <= 45 and not title.startswith("Killed by"): title += " | Killed by AI"
    y0, y1 = min(i["dateClose"] for i in items)[:4], max(i["dateClose"] for i in items)[:4]
    span = f"in {y0}" if y0 == y1 else f"between {y0} and {y1}"
    famous = [i["name"] for i in sorted(items, key=lambda i: len(i["name"]))[:3]]   # short names are usually the famous ones
    famous = ", ".join(famous[:-1]) + " and " + famous[-1] if len(famous) > 1 else "".join(famous)
    yrs = y0 if y0 == y1 else f"{y0}-{y1}"
    meta = f"{meta_lead}: {n} deaths ({yrs}) including {famous}. Dates, cause of death and a source for each."
    if len(meta) > 160:
        meta = f"{meta_lead}: {n} deaths {span}, each with launch date, shutdown date, cause of death and source."
    from collections import Counter as _C
    type_noun = {"app": ("app", "apps"), "model": ("model", "models"), "service": ("service", "services"),
                 "startup": ("startup", "startups"), "hardware": ("hardware device", "hardware devices")}
    by_type = _C(i["type"] for i in items)
    by_year = _C(i["dateClose"][:4] for i in items)
    oldest, newest = items[-1], items[0]
    intro = (f"{lead} ("
             + ", ".join(f"{v} {type_noun.get(k, (k, k + 's'))[v != 1]}" for k, v in by_type.most_common()) + "). "
             + "By year: " + ", ".join(f"{y}: {v}" for y, v in sorted(by_year.items())) + ". "
             + f"The first was {oldest['name']} ({fmt_date(oldest['dateClose'])}); the most recent is {newest['name']} ({fmt_date(newest['dateClose'])}). "
             + _killer_stats(items)
             + f"Each tombstone links its source.")
    short = lambda d: datetime.strptime(d, "%Y-%m-%d").strftime("%b %-d, %Y")
    rows = "".join(f'<a class="row" href="{product_url(i)}"><span><b>{esc(i["name"])}</b><small>{esc(sc_label(i["causeOfDeath"]))} · {TYPE_LABEL.get(i["type"], i["type"])}</small></span><span class="when"><time datetime="{i["dateClose"]}">{short(i["dateClose"])}</time></span></a>' for i in items)
    jsonld = {"@context": "https://schema.org", "@graph": [
        {"@type": "BreadcrumbList", "itemListElement": [
            {"@type": "ListItem", "position": 1, "name": "Killed by AI", "item": SITE_URL},
            {"@type": "ListItem", "position": 2, "name": "By killer", "item": SITE_URL + "killed-by/"},
            {"@type": "ListItem", "position": 3, "name": label, "item": url}]},
        {"@type": "ItemList", "name": f"AI products {label[0].lower() + label[1:]}", "numberOfItems": n,
         "itemListElement": [{"@type": "ListItem", "position": k + 1, "name": i["name"], "url": product_url(i)} for k, i in enumerate(items)]}]}
    out = tpl
    if n < KILLER_INDEX_MIN:   # a two-entry list adds little over the tombstones themselves: keep it for readers, out of search
        out = out.replace('<meta name="robots" content="index, follow, max-image-preview:large, max-snippet:-1">', '<meta name="robots" content="noindex, follow">', 1)
    for k, v in {"{{TITLE}}": esc(title), "{{META_DESC}}": esc(meta), "{{URL}}": url, "{{CRUMB}}": crumb_items(url, label, ("By killer", "/killed-by/")),
                 "{{H1}}": esc(label), "{{INTRO}}": esc(intro), "{{NAV}}": site_nav("/"), "{{AFTER}}": "",
                 "{{ACC}}": "var(--red)", "{{ACC_TEXT}}": "var(--red-text)", "{{ROWS}}": rows, "{{FOOTER_LINKS}}": footer_links(), "{{JSONLD}}": json.dumps(jsonld, indent=2, ensure_ascii=False)}.items():
        out = out.replace(k, v)
    return out


# ---------- Dashboards for /layoffs/ and /funding/ ----------
DASH_CSS = """
/* Shared by /layoffs/ and /funding/. Colours, type and the site menu come from SITE_HEAD; each page sets --acc and --wrap. */
*,*::before,*::after{box-sizing:border-box;margin:0;padding:0}
html{-webkit-text-size-adjust:100%}
body{font-family:var(--sans);background:var(--bg);color:var(--text);line-height:1.55;min-height:100vh}
a{color:inherit}
.header,main,.site-footer{max-width:var(--wrap);margin-inline:auto;padding-inline:var(--gutter)}
.header{padding-top:2.5rem;padding-bottom:1.5rem}
.header h1{font-family:var(--serif);font-size:clamp(2rem,5vw,3rem);font-weight:700;letter-spacing:-.015em;line-height:1.1}
.header h1 span{color:var(--acc)}
.lede{max-width:44rem;margin-top:.75rem;color:var(--text-muted);font-size:1.0625rem;line-height:1.5}
.lede a,.aside a,.last-updated a,.prose a,.site-footer a,.layoff-meta a,.fund-meta a,.recent a,a.hbar .hbar-name,a.tile.txt .tile-val,a.tile:not(.txt) .tile-sub{text-decoration:underline;text-decoration-color:var(--line);text-decoration-thickness:1px;text-underline-offset:3px}
.lede a:hover,.aside a:hover,.last-updated a:hover,.prose a:hover,.site-footer a:hover,.layoff-meta a:hover,.fund-meta a:hover,.recent a:hover,a.hbar:hover .hbar-name,a.tile.txt:hover .tile-val,a.tile:not(.txt):hover .tile-sub{color:var(--acc);text-decoration-color:var(--acc)}

/* figures: label, value, one line of context; no boxes */
.tiles{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:1.25rem 2.5rem;padding:1.25rem 0 1.5rem;border-top:1px solid var(--border)}
.tile{display:flex;flex-direction:column;min-width:0;color:inherit;text-decoration:none}
.tile-lbl{font-size:.875rem;color:var(--text-muted)}
.tile-val{font-size:1.5rem;font-weight:700;line-height:1.2;color:var(--acc);overflow-wrap:anywhere}
.tile.txt .tile-val{padding-block:.1875rem;font-size:1.125rem;font-weight:600;line-height:1.3;color:var(--text)}
.tile-sub{margin-top:.125rem;font-size:.8125rem;line-height:1.45;color:var(--text-dim)}

/* chart sections */
.dash-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:1.75rem 3rem}
.dcard{min-width:0;padding-top:1.125rem;border-top:1px solid var(--border)}
.dcard.wide{grid-column:1/-1}
.dcard h2{font-size:.875rem;font-weight:600;line-height:1.4}
.dnote{max-width:44rem;margin-bottom:.875rem;font-size:.8125rem;line-height:1.5;color:var(--text-dim)}
.dnote.after{margin:.75rem 0 0}
.vbars{display:flex;gap:.5rem;height:200px}
.vbars:not(.many){max-width:34rem}
.vbar{flex:1;min-width:0;display:flex;flex-direction:column;align-items:center;gap:.375rem}
/* the value sits on top of its bar: the padding keeps room for it above a full-height bar */
.vbar-track{flex:1;min-height:0;width:100%;display:flex;flex-direction:column;justify-content:flex-end;align-items:center;gap:.125rem;padding-top:1.5rem}
.vbar-val{flex:none;font-size:.8125rem;line-height:1.25;color:var(--text-muted);white-space:nowrap}
.vbar-fill{flex:none;width:100%;height:var(--h);min-height:2px;background:var(--acc);opacity:.7;border-radius:2px 2px 0 0}
.vbar-lbl{flex:none;font-size:.8125rem;line-height:1.25;color:var(--text-dim);text-align:center;white-space:nowrap}
.vbar:hover .vbar-fill{opacity:.85}
.vbar:hover .vbar-val,.vbar:hover .vbar-lbl{color:var(--text)}
.vbar.now .vbar-fill{opacity:1}
.vbar.now .vbar-val,.vbar.now .vbar-lbl{color:var(--acc);font-weight:600}
.hbars{list-style:none}
.hbar{display:grid;grid-template-columns:minmax(0,9.5rem) minmax(0,1fr) auto;align-items:center;gap:.75rem;min-height:30px;padding-block:.1875rem;font-size:.875rem;color:inherit;text-decoration:none}
.hbar-name{min-width:0;line-height:1.25;overflow-wrap:break-word}
.hbar-track{display:block;height:6px}
.hbar-fill{display:block;height:100%;width:var(--w);min-width:2px;background:var(--acc);opacity:.7;border-radius:1px}
a.hbar:hover .hbar-fill{opacity:1}
.hbar-val{min-width:3.25rem;text-align:right;font-size:.8125rem;color:var(--text-muted)}
.recent{list-style:none}
.recent li{display:flex;align-items:baseline;gap:.75rem;padding:.4375rem 0;border-bottom:1px solid var(--border);font-size:.875rem}
.recent li:last-child{border-bottom:0}
.recent a{min-width:0;margin-right:auto;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.recent em{flex:none;font-style:normal;font-weight:600;color:var(--acc)}
.recent span{flex:none;min-width:4.5rem;text-align:right;font-size:.8125rem;color:var(--text-dim);white-space:nowrap}
.dash-foot{margin-top:1.75rem;padding-top:.875rem;border-top:1px solid var(--border)}
.aside{display:flex;flex-wrap:wrap;gap:0 1.5rem;font-size:.9375rem}
.aside a{display:inline-flex;align-items:center;min-height:32px}
.last-updated{margin-top:.25rem;font-size:.8125rem;color:var(--text-dim)}

/* the list: title, sticky search / sort / tabs, hairline rows */
.list-title{margin-top:2.5rem;font-family:var(--serif);font-size:1.375rem;font-weight:700;line-height:1.25}
.lctrl{position:sticky;top:0;z-index:5;display:flex;flex-wrap:wrap;align-items:center;gap:.5rem 1.25rem;padding-top:.75rem;background:var(--bg)}
.lsearch{flex:1 1 280px;min-width:0;max-width:420px;min-height:44px;padding:0 .875rem;background:transparent;border:1px solid var(--border);border-radius:var(--radius);color:var(--text);font:inherit;font-size:.9375rem}
.lsearch::placeholder{color:var(--text-dim)}
.lsearch:hover,.lsort:hover{border-color:var(--line)}
.lsort{min-height:44px;padding:0 .75rem;background:var(--bg);border:1px solid var(--border);border-radius:var(--radius);color:var(--text);font:inherit;font-size:.875rem;cursor:pointer}
.lcount{margin-left:auto;font-size:.8125rem;color:var(--text-muted);white-space:nowrap}
.chips{flex-basis:100%;display:flex;flex-wrap:wrap;gap:0 1.5rem;border-bottom:1px solid var(--border)}
.chipf{min-height:44px;padding:0;background:none;border:0;font:inherit;font-size:.9375rem;color:var(--text-muted);cursor:pointer;white-space:nowrap}
.chipf:hover{color:var(--text)}
.chipf.on{color:var(--text);font-weight:600;box-shadow:inset 0 -2px 0 var(--acc)}
.list{margin-bottom:3rem}
.list .empty{padding:2rem 0;color:var(--text-muted)}
.layoff-row,.fund-row{padding:1rem 0;border-bottom:1px solid var(--border)}
.list>:nth-last-child(1 of [data-sort-row]:not([hidden])){border-bottom:0}
.layoff-row:target,.fund-row:target{padding-left:.75rem;box-shadow:inset 2px 0 0 var(--acc)}
.layoff-header,.fund-header{display:flex;align-items:baseline;justify-content:space-between;gap:1rem}
.layoff-company,.fund-name{font-size:1.0625rem;font-weight:600;line-height:1.3}
.fund-name a{text-decoration:none}
.fund-name a:hover{color:var(--acc)}
.layoff-count,.fund-amount{flex:none;font-size:1.0625rem;font-weight:700;line-height:1.3;color:var(--acc);white-space:nowrap}
.rank{margin-right:.25rem;font-size:.8125rem;font-weight:400;color:var(--text-dim)}
.list.unranked .rank{display:none}
.badge-new{margin-left:.5rem;font-size:.8125rem;font-weight:600;color:var(--acc)}
.layoff-desc,.fund-desc{max-width:48rem;margin-top:.375rem;font-size:.9375rem;line-height:1.55;color:var(--text-muted)}
.layoff-meta,.fund-meta{margin-top:.5rem;font-size:.8125rem;line-height:1.6;color:var(--text-dim)}
.layoff-meta a,.fund-meta a{color:var(--text-muted)}
/* the separator stays at the end of a line, never at the start of the next */
.tag{white-space:nowrap}
.tag:not(:last-child)::after{content:"\\00A0\\00B7" / "";display:inline-block;color:var(--text-dim)}
@media(min-width:601px){.layoff-row,.fund-row,.list a{scroll-margin-top:calc(var(--lctrl-h,160px) + .75rem)}}
.to-filters{position:fixed;right:1rem;bottom:4.25rem;z-index:50;display:none;align-items:center;justify-content:center;height:44px;padding:0 .75rem;background:var(--bg);border:1px solid var(--border);border-radius:var(--radius);color:var(--text-muted);font:inherit;font-size:.8125rem;line-height:1;cursor:pointer}
.to-filters:hover{border-color:var(--acc);color:var(--acc)}

.site-footer{padding-bottom:3rem;font-size:.875rem;line-height:1.7;color:var(--text-dim)}
.site-footer::before{content:"";display:block;margin-bottom:1.5rem;border-top:1px solid var(--border)}
.site-footer a{color:var(--text-muted)}

@media(max-width:700px){.dash-grid{grid-template-columns:minmax(0,1fr)}.dcard.wide{grid-column:auto}}
@media(max-width:600px){
.header{padding-top:1.5rem;padding-bottom:1rem}
.lede{font-size:1rem}
.tiles{grid-template-columns:repeat(2,minmax(0,1fr));gap:1rem 1.5rem}
.tile-val{font-size:1.375rem}
.hbar{grid-template-columns:minmax(0,7.5rem) minmax(0,1fr) auto}
.vbars{height:170px;gap:.375rem}
/* a chart with many bars lies down on phones, so every value keeps a readable size */
.vbars.many{display:block;height:auto}
.vbars.many .vbar{display:grid;grid-template-columns:3.25rem minmax(0,1fr) 2.75rem;align-items:center;gap:0 .625rem;min-height:28px}
.vbars.many .vbar-track{display:contents}
.vbars.many .vbar-lbl{order:-1;text-align:left}
.vbars.many .vbar-lbl br{display:none}
.vbars.many .vbar-fill{width:var(--h);height:6px;min-width:2px;min-height:0;border-radius:1px}
.vbars.many .vbar-val{order:1;text-align:right}
.list-title{margin-top:2rem;font-size:1.1875rem}
.lctrl{position:static;gap:.25rem 1rem}
.lsearch{flex-basis:100%;max-width:none;font-size:16px}
.lsort{flex:1;min-width:0;margin-top:.25rem;font-size:16px}
.chips{gap:0 1.25rem}
.to-filters.visible{display:flex}
}
@media(pointer:coarse){
a.hbar{min-height:40px}
.recent li{align-items:center;padding:0}
.recent a{display:block;line-height:44px}
.aside a{min-height:44px}
.layoff-meta,.fund-meta{line-height:2.25}
.layoff-meta a,.fund-meta a{padding-block:.625rem}
}
@media(prefers-reduced-motion:reduce){*,*::before,*::after{animation:none!important;transition:none!important;scroll-behavior:auto!important}}
/* Windows high contrast drops custom backgrounds: keep the bars and the pressed tab visible */
@media(forced-colors:active){.vbar-fill,.hbar-fill{background:CanvasText;opacity:1}.vbar.now .vbar-fill{background:Highlight}.chipf.on{color:Highlight}}
"""

DASH_JS = """<script>
(function(){
  var list=document.querySelector('.list[data-sortable]'); if(!list) return;
  var rows=[].slice.call(list.querySelectorAll('[data-sort-row]'));
  var q=document.querySelector('.lsearch'), s=document.querySelector('.lsort'), chips=[].slice.call(document.querySelectorAll('.chipf')), cnt=document.querySelector('.lcount');
  var empty=document.createElement('p'); empty.className='empty'; empty.textContent='Nothing matches. Try another search or filter.'; empty.hidden=true; list.appendChild(empty);
  var filt='all';
  function apply(push){
    var term=(q.value||'').trim().toLowerCase(), key=s.value, n=0;
    var keyed=rows.map(function(r,i){return {r:r,i:i}});
    var parts=key.split(':'), f=parts[0], dir=parts[1]==='asc'?1:-1;
    keyed.sort(function(a,b){var x=a.r.dataset[f],y=b.r.dataset[f]; if(f==='name') return x.localeCompare(y)*dir; x=parseFloat(x)||0; y=parseFloat(y)||0; return x===y? a.i-b.i : (x-y)*dir;});
    keyed.forEach(function(o){ var r=o.r, ok=(filt==='all'||(' '+r.dataset.f+' ').indexOf(' '+filt+' ')>-1)&&(!term||r.dataset.text.indexOf(term)>-1); r.hidden=!ok; if(ok){n++;} list.insertBefore(r,empty); });
    empty.hidden=n>0; cnt.textContent='Showing '+n+' of '+rows.length;
    list.classList.toggle('unranked', key!==s.options[0].value);  // #N badges are rank by the default sort only
    if(push){ try{ var u=new URL(location.href); term?u.searchParams.set('q',term):u.searchParams.delete('q'); key!==s.options[0].value?u.searchParams.set('sort',key):u.searchParams.delete('sort'); filt!=='all'?u.searchParams.set('f',filt):u.searchParams.delete('f'); history.replaceState(null,'',u.pathname+u.search+u.hash);}catch(e){} }
  }
  chips.forEach(function(c){c.addEventListener('click',function(){filt=c.dataset.f; chips.forEach(function(x){var on=x===c; x.classList.toggle('on',on); x.setAttribute('aria-pressed',on)}); apply(true);});});
  q.addEventListener('input',function(){apply(true)}); s.addEventListener('change',function(){apply(true)});
  try{ var p=new URLSearchParams(location.search); if(p.get('q')) q.value=p.get('q'); if(p.get('sort')&&[].some.call(s.options,function(o){return o.value===p.get('sort')})) s.value=p.get('sort');
    if(p.get('f')){ chips.forEach(function(c){ if(c.dataset.f===p.get('f')){ filt=c.dataset.f; chips.forEach(function(x){x.classList.toggle('on',x===c); x.setAttribute('aria-pressed',x===c)}); } }); } }catch(e){}
  apply(false);
  // #anchor targets: keep them clear of the sticky bar, and un-filter the list if the target row is hidden
  var bar=document.querySelector('.lctrl'), root=document.documentElement;
  function barH(){ if(bar) root.style.setProperty('--lctrl-h', bar.offsetHeight+'px'); }
  barH(); if(window.ResizeObserver&&bar) new ResizeObserver(barH).observe(bar);
  function unhide(id){ var el=null; try{ el=id&&document.getElementById(decodeURIComponent(id)); }catch(e){}
    if(!el||!el.hasAttribute('data-sort-row')||!el.hidden) return null;
    q.value=''; filt='all'; chips.forEach(function(x){var on=x.dataset.f==='all'; x.classList.toggle('on',on); x.setAttribute('aria-pressed',on)}); apply(true); return el; }
  document.addEventListener('click',function(e){ var a=e.target.closest&&e.target.closest('a[href^="#"]'); if(a) unhide(a.getAttribute('href').slice(1)); });
  window.addEventListener('hashchange',function(){ var el=unhide(location.hash.slice(1)); if(el) el.scrollIntoView(); });
  if(location.hash){ var t=unhide(location.hash.slice(1)); if(t) requestAnimationFrame(function(){ t.scrollIntoView(); }); }
  // phones: the filter bar is not sticky there, so offer a way back to it from deep in the list
  if(bar){
    var btn=document.createElement('button'); btn.type='button'; btn.className='to-filters'; btn.setAttribute('aria-label','Back to filters'); btn.title='Back to filters'; btn.textContent='Filters ↑';
    btn.addEventListener('click',function(){ var reduce=window.matchMedia&&matchMedia('(prefers-reduced-motion: reduce)').matches; bar.scrollIntoView({behavior:reduce?'auto':'smooth',block:'start'}); });
    document.body.appendChild(btn);
    // shown while the list runs past the bottom of the screen, so it never sits on the notes or the footer after it
    var tick=false; function vis(){ tick=false; btn.classList.toggle('visible', bar.getBoundingClientRect().bottom<0 && list.getBoundingClientRect().bottom>window.innerHeight); }
    window.addEventListener('scroll',function(){ if(!tick){ tick=true; requestAnimationFrame(vis); } },{passive:true}); vis();
  }
})();
</script>"""


def dash_tile(val, label, sub="", href=None, hero=False, txt=False):
    tag = f'a href="{href}"' if href else "div"
    cls = "tile" + (" hero" if hero else "") + (" txt" if txt else "")
    return (f'<{tag} class="{cls}"><span class="tile-lbl">{label}</span><span class="tile-val">{val}</span>'
            + (f'<span class="tile-sub">{sub}</span>' if sub else "") + f'</{tag.split()[0]}>')


def dash_vbars(items, now_label=None):
    """Column chart. With more than 8 bars it gets .many, which turns it into horizontal bars on phones."""
    mx = max((v for _, v, _ in items), default=1) or 1
    return (f'<div class="vbars{" many" if len(items) > 8 else ""}" role="img" aria-label="' + esc(", ".join(f"{l}: {d or 0}" for l, _, d in items)) + '">' + "".join(
        f'<div class="vbar{" now" if l == now_label else ""}" style="--h:{v / mx * 100:.1f}%"><div class="vbar-track">'
        f'<span class="vbar-val">{d if v else ""}</span><div class="vbar-fill"></div></div><span class="vbar-lbl">{esc(l).replace(" ", " <br>")}</span></div>' for l, v, d in items) + "</div>")


def dash_hbars(items):
    mx = max((v for _, v, _, _ in items), default=1) or 1
    out = []
    for l, v, d, href in items:
        tag = f'a class="hbar" href="{href}"' if href else 'div class="hbar"'
        out.append(f'<li><{tag}><span class="hbar-name" title="{esc(l)}">{esc(l)}</span><span class="hbar-track"><span class="hbar-fill" style="--w:{v / mx * 100:.1f}%"></span></span>'
                   f'<span class="hbar-val">{d}</span></{tag.split()[0]}></li>')
    return '<ol class="hbars">' + "".join(out) + "</ol>"


def dash_card(title, note, body, wide=False):
    return f'<section class="dcard{" wide" if wide else ""}"><h2>{title}</h2>' + (f'<p class="dnote">{note}</p>' if note else "") + body + "</section>"


def dash_controls(title, placeholder, sorts, chips):
    opts = "".join(f'<option value="{v}">{esc(l)}</option>' for v, l in sorts)
    ch = "".join(f'<button type="button" class="chipf{" on" if i == 0 else ""}" data-f="{v}" aria-pressed="{"true" if i == 0 else "false"}">{esc(l)}{f" ({n})" if n is not None else ""}</button>'
                 for i, (v, l, n) in enumerate(chips))
    # the title scrolls away; only the search, sort and tabs stay stuck to the top
    return (f'<h2 class="list-title" id="list">{title}</h2><div class="lctrl" role="search">'
            f'<input class="lsearch" type="search" placeholder="{esc(placeholder)}" aria-label="{esc(placeholder)}" autocomplete="off" autocapitalize="none" autocorrect="off" spellcheck="false" enterkeyhint="search">'
            f'<select class="lsort" aria-label="Sort by">{opts}</select><p class="lcount" aria-live="polite"></p>'
            f'<div class="chips" role="group" aria-label="Filter">{ch}</div></div>')


def fmt_money_m(m):
    if m >= 1000:
        return f"${m / 1000:.1f}B".replace(".0B", "B")
    if m >= 1:
        return f"${m:,.0f}M"
    return f"${m * 1000:,.0f}K"


def fmt_k(n):
    if n >= 1000:
        return f"{n / 1000:.1f}k".replace(".0k", "k")
    return str(n)


# ---------- /will-ai-take-my-job/: the AI job risk test ----------
# Search aliases for the SOC titles people actually type ("programmer", "nurse"), comma-separated: the search
# ranks a query that equals a whole alias first, so each comma-separated phrase is one thing a person might type.
JOB_ALIASES = {
    "15-1252": "software engineer, software developer, developer, engineer, programmer, coder, backend, back end, frontend, front end, full stack, game developer, prompt engineer",
    "15-1253": "qa, tester, quality assurance, test engineer",
    "15-1251": "programmer, coder",
    "15-1254": "web developer, frontend",
    "15-1255": "ux designer, ui designer, product designer, web designer",
    "29-1141": "nurse, rn, registered nurse",
    "25-2021": "teacher, primary school teacher, elementary teacher",
    "25-2031": "teacher, high school teacher, secondary teacher",
    "23-1011": "lawyer, attorney, solicitor",
    "13-2011": "accountant, auditor, cpa",
    "27-1024": "graphic designer, designer",
    "53-3032": "truck driver, driver, trucker, lorry driver, hgv driver",
    "53-3054": "taxi driver, uber driver, lyft driver, rideshare driver",
    "53-3033": "delivery driver, van driver",
    "41-2011": "cashier, checkout",
    "41-2031": "sales, sales associate, retail sales, shop assistant, store associate",
    "35-2014": "cook, line cook",
    "35-3023": "barista",
    "47-2111": "electrician",
    "47-2152": "plumber",
    "29-1215": "doctor, physician, gp, family doctor",
    "29-1051": "pharmacist",
    "13-1071": "hr, recruiter, human resources, talent acquisition",
    "13-1161": "marketing, marketing specialist, marketer, seo, digital marketing, growth marketing, market research, social media, content creator, influencer",
    "11-2021": "marketing manager, head of marketing, cmo",
    "15-2051": "data scientist, data analyst, analytics, machine learning, ml engineer, ai engineer, data engineer",
    "15-2041": "statistician",
    "15-1211": "analyst, business analyst, systems analyst, it analyst",
    "15-1212": "cybersecurity, security analyst, infosec",
    "15-1232": "it support, help desk, tech support",
    "15-1244": "sysadmin, system administrator, devops, network admin",
    "43-6014": "secretary, admin assistant, administrative assistant, office assistant, virtual assistant, va",
    "43-6011": "executive assistant, ea, pa, personal assistant",
    "43-4171": "receptionist, front desk",
    "43-9021": "data entry, typist",
    "43-3031": "bookkeeper, accounting clerk",
    "43-3071": "bank teller, teller",
    "43-1011": "office manager, office supervisor",
    "23-2011": "paralegal, legal assistant",
    "27-3023": "journalist, reporter, news",
    "27-3043": "writer, author, copywriter, content writer, blogger, content creator",
    "27-3042": "technical writer, documentation",
    "27-3091": "translator, interpreter, localization",
    "27-3041": "editor, copy editor",
    "27-3031": "pr, public relations, communications, comms",
    "13-2052": "financial advisor, wealth manager, financial planner",
    "13-2051": "financial analyst, investment analyst, equity research",
    "41-9022": "real estate agent, realtor, estate agent",
    "11-1021": "manager, general manager, operations manager, coo",
    "11-3021": "it manager, cto, engineering manager, head of engineering",
    "11-3031": "cfo, finance manager, finance director, finance",
    "11-2022": "sales manager, head of sales",
    "41-4012": "sales rep, account executive, salesperson, b2b sales",
    "41-3091": "sales representative, saas sales, account executive, account manager",
    "13-1082": "project manager, scrum master, program manager, product manager",
    "27-1014": "animator, vfx, 3d artist, motion designer",
    "27-4021": "photographer",
    "29-1123": "physiotherapist, physical therapist",
    "31-1131": "nursing assistant, care assistant, caregiver, cna",
    "33-3051": "police officer, cop",
    "33-2011": "firefighter",
    "35-3031": "waiter, waitress, server",
    "37-2011": "janitor, cleaner",
    "49-3023": "mechanic, car mechanic, auto technician",
    "53-7062": "warehouse worker, laborer, mover",
    "13-1111": "consultant, management consultant, strategy consultant",
    "17-2051": "civil engineer",
    "17-2141": "mechanical engineer",
    "17-1011": "architect",
    "13-2072": "loan officer, mortgage advisor",
    "13-2053": "underwriter, insurance underwriter",
    "25-9045": "teaching assistant, ta, teacher assistant, teacher aide",
    "39-9011": "nanny, childcare, babysitter",
    "39-5012": "hairdresser, barber, stylist",
    "43-4051": "customer service, support agent, call center, customer support, customer success",
    "41-9041": "telemarketer, cold caller, sdr, bdr",
    "11-1011": "ceo, founder, chief executive, entrepreneur, business owner, self employed",
    "11-9032": "principal, school principal, head teacher",
    "13-1041": "compliance officer",
    "13-2041": "credit analyst, risk analyst, fraud analyst",
    "11-3121": "hr manager, people manager, head of people",
    "43-3051": "payroll",
    "11-9111": "healthcare manager, hospital administrator",
    "29-1292": "dental hygienist",
    "27-2012": "producer, director, film director",
    "27-1011": "art director, creative director",
    "21-1018": "therapist, counselor, mental health",
    "19-3033": "psychologist",
    "13-1151": "trainer, learning and development, l&d",
    "15-1242": "dba, database administrator",
    "13-1081": "logistics, supply chain",
    "27-3011": "radio dj, broadcaster, presenter",
}
POPULAR_JOBS = [["15-1252", "Software developer"], ["43-4051", "Customer service"], ["13-1161", "Marketing"], ["13-2011", "Accountant"], ["27-1024", "Graphic designer"],
                ["29-1141", "Nurse"], ["25-2031", "Teacher"], ["27-3043", "Writer"], ["13-1071", "HR / recruiter"], ["53-3032", "Truck driver"]]


JOB_RISK_SOURCES = ["layoffs.json", "job-risk-template.html", "data/microsoft-ai-applicability-scores.csv", "data/bls-projections-2025-35.json"]


def soc_role(soc):
    """Map a SOC code onto the role tags used in layoffs.json (roles.json)."""
    exact = {
        "43-4051": "customer-support", "41-9041": "sales", "27-3091": "translation", "13-1041": "compliance",
        "27-3041": "content", "27-3042": "content", "27-3043": "content", "27-3023": "content", "27-3031": "marketing", "43-9081": "content",
        "11-2011": "marketing", "11-2021": "marketing", "11-2032": "marketing", "11-2033": "marketing", "13-1161": "marketing", "41-3011": "ad-operations",
        "13-2011": "finance", "43-3031": "finance", "43-3051": "finance", "13-2051": "finance", "11-3031": "finance",
        "13-1071": "hr", "11-3121": "hr", "13-1141": "hr", "43-4161": "hr", "13-1151": "hr",
        "13-2041": "risk-fraud", "13-2061": "risk-fraud", "13-2053": "risk-fraud", "13-1031": "risk-fraud",
        "13-1111": "professional-services", "13-1081": "operations", "11-3013": "operations", "11-3071": "operations", "11-1021": "middle-management",
        "13-1082": "product", "15-1255": "product",
    }
    # Codes the prefix fallbacks below would pair with unrelated layoffs (a CEO is not middle management, a mail
    # carrier is not Oracle's operations cut, a judge is not a law-firm job): no role, so the page says "0 so far".
    exact.update(dict.fromkeys([
        "11-1011", "11-1031", "11-9013", "11-9021", "11-9031", "11-9032", "11-9033", "11-9051", "11-9071", "11-9072", "11-9081",
        "11-9131", "11-9151", "11-9161", "11-9171", "11-9179", "41-9011", "41-9012", "43-5021", "43-5031", "43-5041", "43-5051",
        "43-5052", "43-5053", "43-5111", "23-1012", "23-1021", "23-1022", "23-1023"], ""))
    if soc in exact:
        return exact[soc]
    if soc.startswith(("15-125",)):
        return "engineering"
    if soc.startswith("15-12"):
        return "it"
    if soc.startswith("23-"):
        return "legal"
    if soc.startswith("41-") and not soc.startswith(("41-2",)):
        return "sales"
    if soc.startswith("43-5"):
        return "operations"
    if soc.startswith("43-"):
        return "admin"
    if soc.startswith("11-"):
        return "middle-management"
    return ""


def render_job_risk(ldata):
    import bisect
    import csv
    roles_map = json.loads((ROOT / "roles.json").read_text())
    rows = list(csv.DictReader((ROOT / "data" / "microsoft-ai-applicability-scores.csv").open()))
    rows = [(r["SOC Code"], r["title"], float(r["ai_applicability_score"])) for r in rows]
    n = len(rows)
    scores_sorted = sorted(r[2] for r in rows)
    # share of the n occupations with a strictly lower score, rounded down: at most 99, so never "100% are less exposed"
    pct = {r[0]: 100 * bisect.bisect_left(scores_sorted, r[2]) // n for r in rows}

    def job_alias(soc):  # every postsecondary field answers to "professor" (no "teacher": the titles already say Teachers)
        a = JOB_ALIASES.get(soc, "")
        return (a + ", " if a else "") + "professor, lecturer, university lecturer, college professor, faculty, academic" if soc.startswith("25-1") else a
    by_role = {}
    for l in ldata:
        for r in l.get("roleTags", []):
            if r != "various":
                by_role.setdefault(r, []).append(l)
    role_info = {r: {"label": roles_map.get(r, r), "jobs": sum(x["jobs"] for x in ls), "n": len(ls), "page": len(ls) >= 2,
                     "top": [[x["company"], x["jobs"], fmt_month(x["date"])] for x in sorted(ls, key=lambda x: -x["jobs"])[:4]]}
                 for r, ls in by_role.items()}
    occ = [[soc, title, round(score, 3), pct[soc], soc_role(soc) if soc_role(soc) in role_info else "", job_alias(soc)]
           for soc, title, score in sorted(rows, key=lambda r: r[1])]
    missing = [s for s in list(JOB_ALIASES) + [j for j, _ in POPULAR_JOBS] if s not in pct]
    if missing:
        print(f"⚠️  job risk: aliases for unknown SOC codes {missing}")
    top = sorted(rows, key=lambda r: -r[2])
    bottom = sorted(rows, key=lambda r: r[2])

    def table(items, start=1, bars=True):  # bars: a small bar beside each score (left out where every score is about zero)
        bar = (lambda s: f'<span class="mini"><span style="--w:{s / top[0][2] * 100:.0f}%"></span></span>') if bars else (lambda s: "")
        return ('<table class="rank-table"><thead><tr><th scope="col">#</th><th scope="col">Occupation</th><th scope="col">Score</th></tr></thead><tbody>'
                + "".join(f'<tr><td>{start + k}</td><td><a href="#test" data-job="{soc}" rel="nofollow">{esc(t)}</a></td><td>{bar(s)}{s:.2f}</td></tr>' for k, (soc, t, s) in enumerate(items))
                + "</tbody></table>")

    all_rows = "".join(f'<tr><td>{k + 1}</td><td><a href="#test" data-job="{soc}" rel="nofollow">{esc(t)}</a></td><td>{s:.2f}</td></tr>' for k, (soc, t, s) in enumerate(top))
    # common jobs with a US government forecast (BLS), most exposed first
    bls = json.loads((ROOT / "data" / "bls-projections-2025-35.json").read_text())["occupations"]
    bls.sort(key=lambda x: (-pct[x["soc"]], x["label"]))

    def signed(v):
        return f"+{v}%" if v > 0 else f"\u2212{-v}%" if v < 0 else "0%"

    def layoffs_cell(soc):
        r = role_info.get(soc_role(soc))
        if not r:
            return "0"
        return f'<a href="/jobs/{soc_role(soc)}/">{r["n"]}</a>' if r["page"] else str(r["n"])
    bls_table = ('<table class="job-table"><thead><tr><th scope="col">Job</th><th scope="col">AI exposure</th><th scope="col">US jobs by 2035</th><th scope="col">AI layoffs tracked</th></tr></thead><tbody>'
                 + "".join(f'<tr><th scope="row"><a href="#test" data-job="{x["soc"]}" rel="nofollow">{esc(x["label"])}</a></th><td><span class="exp"><i style="--w:{pct[x["soc"]]}%"></i><span>{pct[x["soc"]]}%</span></span></td>'
                           f'<td{" class=" + chr(34) + "dn" + chr(34) if x["change_pct"] < 0 else ""}><a href="{x["source"]}" target="_blank" rel="noopener">{signed(x["change_pct"])}</a></td><td>{layoffs_cell(x["soc"])}</td></tr>' for x in bls)
                 + "</tbody></table>")
    most_cut = [lc_label(v["label"]) for _, v in sorted(role_info.items(), key=lambda kv: (-kv[1]["n"], -kv[1]["jobs"]))]
    total_jobs = sum(l["jobs"] for l in ldata)
    url = SITE_URL + "will-ai-take-my-job/"
    n_companies = len({company_key(l["company"]) for l in ldata})
    faq = [
        ("Will AI take my job?", f"For most people AI is more likely to change the job than remove it, but the risk depends heavily on what you do. Writers, translators and customer service representatives do a lot of work that AI can already help with. Roofers and dredge operators do almost none. We have tracked {total_jobs:,} jobs cut at {n_companies} companies that gave AI as a reason. The test on this page scores your occupation and the way you work."),
        ("Which jobs are most at risk from AI?", "By Microsoft's AI applicability score, the most exposed occupations are " + ", ".join(t for _, t, _ in top[:6]) + f". In our layoffs tracker, companies citing AI mention {most_cut[0]} most often, followed by {most_cut[1]} and {most_cut[2]}."),
        ("Which jobs are safest from AI?", "Physical jobs score lowest: " + ", ".join(t for _, t, _ in bottom[:6]) + ". A low score only means that chatbots are of little use for the work. Robots, or a weak economy, can still cost those jobs."),
        ("Will AI replace software developers?", "The US Bureau of Labor Statistics expects 10% more software developer jobs in 2035 than in 2025. It expects 7% fewer jobs for computer programmers, a separate and much smaller group. Getting a first job is the harder part: Stanford's payroll data shows employment of 22- to 25-year-olds falling in the most exposed occupations."),
        ("Are young workers more at risk?", "So far, yes. Stanford's Digital Economy Lab found that by June 2026 employment of 22- to 25-year-olds in the most AI-exposed occupations was about 19% below where it would have been had it kept pace with less exposed jobs, mostly because employers hired fewer of them. A December 2026 preprint argues that most of the decline began before ChatGPT."),
        ("How accurate is this AI job risk score?", "Treat it as an informed estimate. The occupation part is Microsoft's measure of how much AI overlaps with the tasks of each job, and its authors stress that overlap is not the same as job loss. The personal part turns three answers into points, and we chose those point values ourselves. The score has not been tested against real job losses."),
    ]
    faq_html = "".join(f'<details class="faq-item"><summary><h3>{esc(q)}</h3></summary><div class="faq-answer"><p>{esc(a)}</p></div></details>' for q, a in faq)
    jsonld = {"@context": "https://schema.org", "@graph": [
        webpage_node(url, "Will AI Take My Job? The AI Job Risk Test", f"Free AI job risk test: score your job against {n} occupations using Microsoft's AI applicability data and {total_jobs:,} real AI layoffs.", lm(JOB_RISK_SOURCES)),
        {"@type": "FAQPage", "@id": url + "#faq", "mainEntity": [{"@type": "Question", "name": q, "acceptedAnswer": {"@type": "Answer", "text": a}} for q, a in faq]},
        {"@type": "BreadcrumbList", "itemListElement": [{"@type": "ListItem", "position": 1, "name": "Killed by AI", "item": SITE_URL}, {"@type": "ListItem", "position": 2, "name": "Will AI take my job?", "item": url}]},
    ]}
    tpl = read_template("job-risk-template.html")
    out = (tpl.replace("{{JSONLD}}", json.dumps(jsonld, indent=1))
           .replace("{{OCC_JSON}}", json.dumps(occ, separators=(",", ":")).replace("</", "<\\/"))
           .replace("{{ROLE_JSON}}", json.dumps(role_info, separators=(",", ":")).replace("</", "<\\/"))
           .replace("{{POPULAR_JSON}}", json.dumps(POPULAR_JOBS))
           .replace("{{BLS_JSON}}", json.dumps({x["soc"]: x["change_pct"] for x in bls}, separators=(",", ":")))
           .replace("{{BLS_TABLE}}", bls_table)
           .replace("{{N_BLS}}", str(len(bls)))
           .replace("{{TOP_TABLE}}", table(top[:10]))
           .replace("{{BOTTOM_TABLE}}", table(bottom[:10], bars=False))
           .replace("{{ALL_ROWS}}", all_rows)
           .replace("{{FAQ}}", faq_html)
           .replace("{{N_OCC}}", str(n))
           .replace("{{TOTAL_JOBS}}", f"{total_jobs:,}")
           .replace("{{TOTAL_COMPANIES}}", str(len({company_key(l["company"]) for l in ldata})))
           .replace("{{FOOTER_LINKS}}", footer_links())
           .replace("{{LAST_UPDATED}}", fmt_date(lm(["layoffs.json"]))))
    publish("will-ai-take-my-job", out)
    print(f"Built will-ai-take-my-job/ with {n} occupations")


def render_jobs_pages(ldata, list_tpl):
    """/jobs/ and /jobs/<role>/: layoffs re-indexed by the roles AI replaced.

    A layoff's job count is the company-wide figure, so it is counted in full under every role it names:
    role figures are "jobs cut in layoffs that named this role", never "jobs in this role"."""
    roles = json.loads((ROOT / "roles.json").read_text())
    total_jobs = sum(l["jobs"] for l in ldata)
    n_companies = len({company_key(l["company"]) for l in ldata})
    this_year = str(datetime.utcnow().year)
    by_role = {}
    for l in ldata:
        for r in l.get("roleTags", ["various"]):
            by_role.setdefault(r, []).append(l)
    # rank by how many layoffs named the role (summed totals overweight whichever roles the mega-layoffs listed)
    ranked = sorted(by_role.items(), key=lambda kv: (-len(kv[1]), -sum(x["jobs"] for x in kv[1])))
    page_roles = [(r, rows) for r, rows in ranked if r != "various" and len(rows) >= 2]
    pages = [r for r, _ in page_roles]
    for r, rows in page_roles:
        label = roles.get(r, r); lc = lc_label(label); L = len(rows); jobs = sum(x["jobs"] for x in rows)
        names = list(dict.fromkeys(company_key(x["company"]) for x in sorted(rows, key=lambda x: -x["jobs"])))
        n = len(names)
        rows = sorted(rows, key=lambda x: -x["jobs"])
        url = f"{SITE_URL}jobs/{r}/"
        title = f"{label} jobs replaced by AI: {L} layoffs"

        def meta_for(k):
            who = f"{L} rounds at {names[0]}" if n == 1 else ", ".join(names[:k]) + (" and more" if k < n else "")
            return f"{L} AI-blamed layoffs named {lc} roles: {who}. {jobs:,} jobs cut in those layoffs (company-wide totals), each sourced."
        meta = next((meta_for(k) for k in range(min(n, 4), 0, -1) if len(meta_for(k)) <= 155), meta_for(1))
        if len(meta) > 155:
            meta = meta[:152].rsplit(" ", 1)[0] + "…"
        by_date = sorted(rows, key=lambda x: x["date"])
        big = rows[0]
        ytd = sum(1 for x in rows if x["date"][:4] == this_year)
        intro = (f"{L} layoffs where the company blamed AI named {lc} among the roles cut"
                 + ("" if n == L else f", all at {names[0]}" if n == 1 else f", at {n} companies") + ". "
                 + f"Together those layoffs cut {jobs:,} jobs. That is the company-wide total, not only {lc} roles, so figures for different roles overlap. "
                 + f"The largest was {company_key(big['company'])} ({big['jobs']:,} jobs, {fmt_month(big['date'])}); "
                 + f"the first was {company_key(by_date[0]['company'])} in {fmt_month(by_date[0]['date'])} and the latest {company_key(by_date[-1]['company'])} in {fmt_month(by_date[-1]['date'])}. "
                 + (f"{ytd} of the {L} came in {this_year}. " if ytd else "")
                 + "Largest first; every row links to its entry and source on the layoffs tracker.")
        rhtml = "".join(f'<a class="row" href="/layoffs/#{slugify(x["company"])}"><span><b>{esc(x["company"])}</b><small>{esc(x["roles"])}</small></span><span class="when"><b>{x["jobs"]:,}</b> jobs · <time datetime="{x["date"][:7]}">{fmt_month(x["date"])}</time></span></a>' for x in rows)
        siblings = "".join(f'<a href="/jobs/{o}/">{esc(roles.get(o, o))} <small>{len(orows)}</small></a>' for o, orows in page_roles if o != r)
        after = f'<nav class="siblings" aria-label="Other roles"><h2>Other roles hit by AI layoffs</h2><div>{siblings}</div></nav>' if siblings else ""
        ld = {"@context": "https://schema.org", "@graph": [
            {"@type": "BreadcrumbList", "itemListElement": [{"@type": "ListItem", "position": 1, "name": "Killed by AI", "item": SITE_URL}, {"@type": "ListItem", "position": 2, "name": "Jobs replaced by AI", "item": SITE_URL + "jobs/"}, {"@type": "ListItem", "position": 3, "name": label, "item": url}]},
            webpage_node(url, title, meta, lm(["layoffs.json"]), {"@type": "CollectionPage"}),
            {"@type": "ItemList", "numberOfItems": L, "itemListElement": [{"@type": "ListItem", "position": k + 1, "name": f'{x["company"]}: {x["jobs"]:,} jobs', "url": SITE_URL + "layoffs/#" + slugify(x["company"])} for k, x in enumerate(rows)]}]}
        out = list_tpl
        for k, v in {"{{TITLE}}": esc(title + " | Killed by AI") if len(title) <= 45 else esc(title), "{{META_DESC}}": esc(meta), "{{URL}}": url, "{{CRUMB}}": crumb_items(url, label, ("Jobs replaced by AI", "/jobs/")),
                     "{{H1}}": f"{esc(label)}: jobs replaced by AI", "{{INTRO}}": esc(intro), "{{ROWS}}": rhtml, "{{AFTER}}": after, "{{NAV}}": site_nav("/layoffs/"),
                     "{{ACC}}": "var(--orange)", "{{ACC_TEXT}}": "var(--orange)", "{{FOOTER_LINKS}}": footer_links(), "{{JSONLD}}": json.dumps(ld, indent=2, ensure_ascii=False)}.items():
            out = out.replace(k, v)
        d = ROOT / "jobs" / r; d.mkdir(parents=True, exist_ok=True); (d / "index.html").write_text(out)
    # index
    url = SITE_URL + "jobs/"
    rhtml = "".join(f'<a class="row" href="/jobs/{r}/"><span><b>{esc(roles.get(r, r))}</b><small>{len({company_key(x["company"]) for x in rows})} companies · {sum(x["jobs"] for x in rows):,} jobs in those layoffs</small></span><span class="when"><b>{len(rows)}</b> layoffs</span></a>' for r, rows in page_roles)
    title = f"Jobs Replaced by AI: {total_jobs:,} Layoffs by Role | Killed by AI"
    meta = f"Which jobs AI is replacing: {total_jobs:,} jobs cut at {n_companies} companies that blamed AI, by role, including customer support, sales and engineering. Sourced."
    top_label = roles.get(pages[0], pages[0]) if pages else "Customer support"
    ld = {"@context": "https://schema.org", "@graph": [
        {"@type": "BreadcrumbList", "itemListElement": [{"@type": "ListItem", "position": 1, "name": "Killed by AI", "item": SITE_URL}, {"@type": "ListItem", "position": 2, "name": "Jobs replaced by AI", "item": url}]},
        webpage_node(url, title, meta, lm(["layoffs.json"]), {"@type": "CollectionPage"}),
        {"@type": "ItemList", "numberOfItems": len(pages), "itemListElement": [{"@type": "ListItem", "position": k + 1, "name": roles.get(r, r), "url": f"{SITE_URL}jobs/{r}/"} for k, r in enumerate(pages)]}]}
    out = list_tpl
    for k, v in {"{{TITLE}}": esc(title), "{{META_DESC}}": esc(meta), "{{URL}}": url, "{{CRUMB}}": crumb_items(url, "Jobs replaced by AI"),
                 "{{H1}}": "Jobs replaced by AI, by role", "{{INTRO}}": esc(f"The roles companies name when they blame layoffs on AI. {total_jobs:,} jobs across {n_companies} companies, re-indexed by the work that was replaced, most-named role first. {top_label} leads by a distance. Each layoff's job count is the company-wide total and is counted under every role it named, so role figures overlap; the per-company figures are on the layoffs tracker."),
                 "{{ROWS}}": rhtml, "{{AFTER}}": "", "{{NAV}}": site_nav("/layoffs/"), "{{ACC}}": "var(--orange)", "{{ACC_TEXT}}": "var(--orange)", "{{FOOTER_LINKS}}": footer_links(), "{{JSONLD}}": json.dumps(ld, indent=2, ensure_ascii=False)}.items():
        out = out.replace(k, v)
    d = ROOT / "jobs"; d.mkdir(exist_ok=True); (d / "index.html").write_text(out)
    return pages


def build_ics(cs_data):
    """deprecations.ics: subscribe to upcoming AI shutdowns in any calendar app."""
    def ics_escape(t):
        return t.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")
    stamp = lm(["coming-soon.json"]).replace("-", "") + "T000000Z"   # content date, so builds are reproducible
    events = []
    for c in sorted(cs_data, key=lambda x: x["dateShutdown"]):
        d = c["dateShutdown"].replace("-", "")
        nxt = (datetime.strptime(c["dateShutdown"], "%Y-%m-%d") + __import__("datetime").timedelta(days=1)).strftime("%Y%m%d")
        uid = slugify(c["name"]) + "@killedbyai.net"
        desc = f'{c["description"]} Replacement: {c["replacement"]}. Source: {c["link"]}'
        events.append("BEGIN:VEVENT\r\nUID:" + uid + "\r\nDTSTAMP:" + stamp + "\r\nDTSTART;VALUE=DATE:" + d + "\r\nDTEND;VALUE=DATE:" + nxt
                      + "\r\nSUMMARY:" + ics_escape("Shutdown: " + c["name"]) + "\r\nDESCRIPTION:" + ics_escape(desc)
                      + "\r\nURL:" + SITE_URL + "coming-soon/#" + slugify(c["name"]) + "\r\nCATEGORIES:AI shutdown\r\nEND:VEVENT")
    return ("BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//Killed by AI//Upcoming AI shutdowns//EN\r\nCALSCALE:GREGORIAN\r\nMETHOD:PUBLISH\r\n"
            "X-WR-CALNAME:Upcoming AI shutdowns | Killed by AI\r\nX-WR-CALDESC:Confirmed shutdown and deprecation dates for AI products and models. Source: killedbyai.net/coming-soon/\r\nREFRESH-INTERVAL;VALUE=DURATION:P1D\r\n"
            + "\r\n".join(events) + "\r\nEND:VCALENDAR\r\n")


def render_index_pages(data, killer_counts, list_tpl):
    """/dead/ (A-Z, every tombstone) and /killed-by/ (every killer with a page)."""
    az = sorted(data, key=lambda i: i["name"].lower())
    short = lambda d: datetime.strptime(d, "%Y-%m-%d").strftime("%b %-d, %Y")
    rows = "".join(f'<a class="row" href="{product_url(i)}"><span><b>{esc(i["name"])}</b><small>{esc(sc_label(i["causeOfDeath"]))} · {esc(killer_label(i["killedBy"]).replace("Killed", "killed", 1))}</small></span><span class="when"><time datetime="{i["dateClose"]}">{short(i["dateClose"])}</time></span></a>' for i in az)
    url = SITE_URL + "dead/"
    ld = {"@context": "https://schema.org", "@graph": [
        {"@type": "BreadcrumbList", "itemListElement": [{"@type": "ListItem", "position": 1, "name": "Killed by AI", "item": SITE_URL}, {"@type": "ListItem", "position": 2, "name": "All tombstones", "item": url}]},
        webpage_node(url, f"All {len(data)} dead AI products, A-Z", "Every tombstone in the AI graveyard, alphabetically.", lm(["graveyard.json"]), {"@type": "CollectionPage"}),
        {"@type": "ItemList", "numberOfItems": len(data), "itemListElement": [{"@type": "ListItem", "position": k + 1, "name": i["name"], "url": product_url(i)} for k, i in enumerate(az)]}]}
    out = list_tpl
    for k, v in {"{{TITLE}}": f"All {len(data)} Dead AI Products, A-Z | Killed by AI", "{{META_DESC}}": esc(f"Every one of the {len(data)} tombstones in the AI graveyard, alphabetically: models, apps, services, startups and hardware, each with dates, cause of death and source."),
                 "{{URL}}": url, "{{CRUMB}}": crumb_items(url, "All tombstones"), "{{H1}}": f"All {len(data)} tombstones, A-Z", "{{INTRO}}": esc("Every dead AI product tracked here, alphabetically. Each page has the launch and death dates, the cause, the killer, and a source."),
                 "{{NAV}}": site_nav("/"), "{{AFTER}}": "", "{{ACC}}": "var(--red)", "{{ACC_TEXT}}": "var(--red-text)", "{{ROWS}}": rows, "{{FOOTER_LINKS}}": footer_links(), "{{JSONLD}}": json.dumps(ld, indent=2, ensure_ascii=False)}.items():
        out = out.replace(k, v)
    d = ROOT / "dead"; d.mkdir(exist_ok=True); (d / "index.html").write_text(out)

    killers = sorted([(k, n) for k, n in killer_counts.items() if n >= 2], key=lambda x: -x[1])
    rows = "".join(f'<a class="row" href="/killed-by/{killer_slug(k)}/"><span><b>{esc(k)}</b><small>{n} AI products killed{" · a cause, not a company" if k in KILLER_PROSE else ""}</small></span><span class="when"><b>{n}</b></span></a>' for k, n in killers)
    url = SITE_URL + "killed-by/"
    ld = {"@context": "https://schema.org", "@graph": [
        {"@type": "BreadcrumbList", "itemListElement": [{"@type": "ListItem", "position": 1, "name": "Killed by AI", "item": SITE_URL}, {"@type": "ListItem", "position": 2, "name": "By killer", "item": url}]},
        webpage_node(url, "Who kills the most AI products?", "AI product deaths by the company responsible.", lm(["graveyard.json"]), {"@type": "CollectionPage"})]}
    out = list_tpl
    for k, v in {"{{TITLE}}": "Who Kills the Most AI Products? | Killed by AI", "{{META_DESC}}": esc(f"AI product shutdowns by the company responsible. {killers[0][0]} leads with {killers[0][1]}. Every killer with two or more dead products has its own page."),
                 "{{URL}}": url, "{{CRUMB}}": crumb_items(url, "By killer"), "{{H1}}": "Killed by whom?", "{{INTRO}}": esc(f"Killers ranked by how many AI products they have shut down. {killers[0][0]} leads with {killers[0][1]}; every killer with two or more kills has its own page listing them. A few are causes rather than companies: products that collapsed on their own, or were killed by the market or by reality."),
                 "{{NAV}}": site_nav("/"), "{{AFTER}}": "", "{{ACC}}": "var(--red)", "{{ACC_TEXT}}": "var(--red-text)", "{{ROWS}}": rows, "{{FOOTER_LINKS}}": footer_links(), "{{JSONLD}}": json.dumps(ld, indent=2, ensure_ascii=False)}.items():
        out = out.replace(k, v)
    d = ROOT / "killed-by"; d.mkdir(exist_ok=True); (d / "index.html").write_text(out)


def render_card(item, killer_counts=None):
    killer_counts = killer_counts or {}
    days = days_between(item["dateOpen"], item["dateClose"])
    lifespan = format_lifespan(days)
    y_open = year(item["dateOpen"])
    y_close = year(item["dateClose"])
    link_html = ""
    if item.get("link"):
        link_html = (
            f'<a class="card-link" href="{esc(item["link"])}" target="_blank" rel="noopener">'
            "Source"
            '<svg xmlns="http://www.w3.org/2000/svg" fill="none" viewBox="0 0 24 24" stroke-width="2" stroke="currentColor">'
            '<path stroke-linecap="round" stroke-linejoin="round" d="M13.5 6H5.25A2.25 2.25 0 003 8.25v10.5A2.25 2.25 0 005.25 21h10.5A2.25 2.25 0 0018 18.75V10.5m-10.5 6L21 3m0 0h-5.25M21 3v5.25"/>'
            "</svg></a>"
        )
    collateral_html = ""
    if item.get("collateral"):
        collateral_html = f'<p class="card-collateral"><b>Collateral damage:</b> {esc(item["collateral"])}</p>'
    slug = item.get("slug") or slugify(item["name"])
    death_type = item.get("deathType", "product-killed")
    new_badge = '<span class="badge-new" title="Added in the last two weeks">New</span>' if is_new(item) else ""
    return f'''<article class="card{" is-new" if new_badge else ""}" id="{slug}" data-type="{esc(item["type"])}" data-death-type="{death_type}" data-name="{esc(item["name"].lower())}" data-killer="{esc(item["killedBy"].lower())}" data-cause="{esc(item["causeOfDeath"].lower())}" data-date-close="{esc(item["dateClose"])}" data-date-open="{esc(item["dateOpen"])}" data-added="{esc(item.get("dateAdded", ""))}" data-days="{days}">
  <header class="card-header">
    <h3 class="card-name"><a href="/dead/{slug}/">{esc(item["name"])}</a>{new_badge}</h3>
    <span class="card-lifespan">{y_open if y_open == y_close else f"{y_open}-{y_close}"}</span>
  </header>
  <p class="card-description">{esc(item["description"])}</p>
  {collateral_html}
  <footer class="card-footer">
    <div class="card-tags">
      <span class="tag">{TYPE_LABEL.get(item["type"], esc(item["type"]))}</span>
      <span class="tag">{esc(sc_label(item["causeOfDeath"]))}</span>
      {('<a class="tag tag-killer" href="/killed-by/' + killer_slug(item["killedBy"]) + '/">Killed by ' + esc(item["killedBy"]) + '</a>') if killer_counts.get(item["killedBy"], 0) >= 2 else ('<span class="tag tag-killer">Killed by ' + esc(item["killedBy"]) + '</span>')}
      <span class="tag card-age">Lived {lifespan}</span>
    </div>
    {link_html}
  </footer>
</article>'''


def build_issue(data, ldata, cs_data, days=7):
    """This week's summary: what was buried, which layoffs were added, what shuts down in the next two weeks."""
    now = datetime.utcnow()
    since = (now - __import__("datetime").timedelta(days=days)).strftime("%Y-%m-%d")
    today = now.strftime("%Y-%m-%d")
    ahead = (now + __import__("datetime").timedelta(days=14)).strftime("%Y-%m-%d")
    short = lambda d: datetime.strptime(d, "%Y-%m-%d").strftime("%b %-d")
    dead = sorted([i for i in data if max(i.get("dateAdded", ""), i["dateClose"]) >= since and i["dateClose"] <= today], key=lambda i: i["dateClose"], reverse=True)
    cuts = sorted([l for l in ldata if l["date"] >= (now - __import__("datetime").timedelta(days=14)).strftime("%Y-%m-%d")], key=lambda l: l["date"], reverse=True)
    soon = sorted([c for c in cs_data if today <= c["dateShutdown"] <= ahead], key=lambda c: c["dateShutdown"])
    def block(title, rows, empty):
        body = f'<ul class="issue">{"".join(rows)}</ul>' if rows else f'<p class="none">{empty}</p>'
        return f"<h3>{title}</h3>{body}"
    parts = [
        block("Buried this week",
              [f'<li><a href="{product_url(i)}"><b>{esc(i["name"])}</b><small>{esc(sc_label(i["causeOfDeath"]))} · {esc(killer_label(i["killedBy"]))}</small></a><span class="when">{short(i["dateClose"])}</span></li>' for i in dead],
              "No new tombstones this week."),
        block("Layoffs blamed on AI, last two weeks",
              [f'<li><a href="/layoffs/#{slugify(l["company"])}"><b>{esc(l["company"])}</b><small>{l["jobs"]:,} jobs · {esc(l["roles"])}</small></a><span class="when">{short(l["date"])}</span></li>' for l in cuts],
              "No new AI-attributed layoffs in the last two weeks."),
        block("Shutting down in the next two weeks",
              [f'<li><a href="/coming-soon/"><b>{esc(c["name"])}</b><small>Killed by {esc(c["killedBy"])}</small></a><span class="when">{short(c["dateShutdown"])}</span></li>' for c in soon],
              "Nothing is scheduled to shut down in the next two weeks."),
    ]
    totals = (f'<p class="totals">Running totals: <b>{len(data)}</b> dead AI products, <b>{sum(l["jobs"] for l in ldata):,}</b> jobs cut with AI named as the reason, '
              f'<b>{len(cs_data)}</b> shutdowns on the calendar.</p>')
    return f"Week to {fmt_date(today)}", "".join(parts) + totals, (len(dead), len(cuts), len(soon))


def temporal_coverage(items):
    """ISO 8601 interval spanning the oldest launch to the newest death."""
    return f'{min(i["dateOpen"] for i in items)}/{max(i["dateClose"] for i in items)}'


def build_jsonld(items):
    """Build an ItemList JSON-LD for structured data."""
    list_items = []
    for i, item in enumerate(items, 1):
        list_items.append({"@type": "ListItem", "position": i, "name": item["name"], "url": product_url(item)})

    return {
        "@context": "https://schema.org",
        "@graph": [
            {
                "@type": "Organization",
                "@id": SITE_URL + "#org",
                "name": "Killed by AI",
                "url": SITE_URL,
                "logo": {"@type": "ImageObject", "url": SITE_URL + "icon-512.png", "width": 512, "height": 512},
                "founder": PERSON_REF,
            },
            {
                "@type": "Person", "@id": PERSON_ID, "name": "Patrik Rojan", "url": SITE_URL + "about/",
                "sameAs": ["https://www.linkedin.com/in/patrik-rojan/"],
            },
            {
                "@type": "WebSite",
                "@id": SITE_URL + "#website",
                "publisher": ORG_REF,
                "url": SITE_URL,
                "name": "Killed by AI",
                "description": "A digital cemetery for discontinued AI models, apps, startups, and hardware.",
            },
            webpage_node(SITE_URL, "Killed by AI: The AI Graveyard", f"{len(items)} dead AI products, each with dates, cause of death, killer and source.",
                         lm(["graveyard.json", "template.html"]), {"@type": "CollectionPage"}),
            {
                "@type": "Dataset",
                "@id": SITE_URL + "api/#graveyard",
                "name": "Killed by AI Graveyard",
                "description": "A dataset of discontinued AI products, models, startups, and hardware: the casualties of the artificial intelligence gold rush.",
                "url": SITE_URL,
                "keywords": "AI graveyard, killed by AI, discontinued AI, deprecated AI models, AI shutdown, dead AI products",
                "isAccessibleForFree": True,
                "creator": PERSON_REF,
                "dateModified": lm(["graveyard.json"]),
                "temporalCoverage": temporal_coverage(items),
                "distribution": {
                    "@type": "DataDownload",
                    "encodingFormat": "application/json",
                    "contentUrl": SITE_URL + "graveyard.json",
                },
            },
            {
                "@type": "ItemList",
                "name": "Discontinued AI Products",
                "numberOfItems": len(items),
                "itemListElement": list_items,
            },
        ],
    }



def security_expiry():
    """First day of the month seven months ahead, so the file only changes once a month."""
    now = datetime.utcnow(); m = now.month + 7
    return f"{now.year + (m - 1) // 12}-{(m - 1) % 12 + 1:02d}-01T00:00:00Z"


def build_llms_txt():
    """llms.txt: a short plain-text map of the site for AI assistants and crawlers."""
    n = len(json.loads((ROOT / "graveyard.json").read_text()))
    return f"""# Killed by AI

> Killed by AI (killedbyai.net) is a graveyard of dead AI products: {n} models, apps, services, startups and devices that were shut down, deprecated or abandoned. Every entry has a launch date, a death date, a cause and a link to its source. The site also tracks layoffs that companies attributed to AI, funding raised by failed AI startups, and AI products with an announced shutdown date.

## Main pages

- [The AI graveyard]({SITE_URL}): every dead AI product, searchable by name, type, year and killer
- [All tombstones A-Z]({SITE_URL}dead/): one page per dead product
- [Upcoming AI shutdowns]({SITE_URL}coming-soon/): announced shutdown and deprecation dates that have not passed yet
- [What to migrate to]({SITE_URL}migrate/): the replacement each vendor named for a retired product
- [AI layoffs tracker]({SITE_URL}layoffs/): job cuts that a company, its CEO or a filing attributed to AI
- [Failed AI startups]({SITE_URL}funding/): startups that shut down, ranked by money raised
- [Killers]({SITE_URL}killed-by/): dead products grouped by the company that ended them
- [Jobs replaced by AI]({SITE_URL}jobs/): the layoffs grouped by role
- [Play]({SITE_URL}play/): a short game, guess which of two dead AI products lived longer
- [About and methodology]({SITE_URL}about/): what counts as a death, how dates are chosen, how entries are verified

## Data

- [graveyard.json]({SITE_URL}graveyard.json): all dead products
- [coming-soon.json]({SITE_URL}coming-soon.json): upcoming shutdowns
- [layoffs.json]({SITE_URL}layoffs.json): AI-attributed layoffs
- [API notes]({SITE_URL}api/): field definitions and terms of use. The data is all rights reserved; reuse needs permission
- [RSS feed]({SITE_URL}feed.xml): newest tombstones
- [Shutdown calendar]({SITE_URL}deprecations.ics): upcoming shutdowns as an .ics file
"""


def build_robots():
    return f'''User-agent: *
Allow: /

Sitemap: {SITE_URL}sitemap.xml
'''


def build_faq(items):
    from collections import Counter

    total = len(items)
    killers = Counter(i["killedBy"] for i in items)
    top_killer, top_count = killers.most_common(1)[0]
    types = Counter(i["type"] for i in items)
    shortest = min(items, key=lambda i: days_between(i["dateOpen"], i["dateClose"]))
    shortest_days = days_between(shortest["dateOpen"], shortest["dateClose"])

    recent_5 = sorted(items, key=lambda i: i["dateClose"], reverse=True)[:5]
    recent_list = ", ".join(i["name"] for i in recent_5)

    sora = next((i for i in items if i.get("slug") == "openai-sora"), None)
    sora_answer = (f"OpenAI shut down the Sora app on April 26, 2026: it cost about $1M a day in compute against fewer than 500K users, and a $1B Disney deal had collapsed. The API followed on September 24, 2026. "
                   f"Full timeline: <a href=\"{product_url(sora)}\">Sora AI shutdown</a>.") if sora else "OpenAI shut down Sora in April 2026 due to unsustainable compute costs."
    def link_for(slug, text):
        it = next((i for i in items if i.get("slug") == slug), None)
        return f'<a href="{product_url(it)}">{esc(text)}</a>' if it else esc(text)
    chatgpt_answer = ("No. ChatGPT itself is alive, but plenty of what shipped inside it is not: "
                      + ", ".join([link_for("chatgpt-plugins", "ChatGPT Plugins"), link_for("openai-gpt-store", "the GPT Store"), link_for("gpt-4o-chatgpt", "GPT-4o"),
                                   link_for("gpt-4-original", "the original GPT-4"), link_for("dall-e-gpt-in-chatgpt", "the DALL·E GPT")])
                      + '. Browse every OpenAI death on the <a href="/killed-by/openai/">OpenAI page</a>.')

    faqs = [
        {
            "q": "What is Killed by AI?",
            "a": f"Killed by AI is an independent tracker of discontinued AI products, models, startups, and hardware. It currently documents {total} casualties of the artificial intelligence industry, including deprecated API models and billion-dollar startup failures."
        },
        {
            "q": "Why did OpenAI shut down Sora?",
            "a": sora_answer
        },
        {
            "q": "Is ChatGPT dead?",
            "a": chatgpt_answer
        },
        {
            "q": "Which company has killed the most AI products?",
            "a": f"{top_killer} leads with {top_count} discontinued products, followed by {killers.most_common(2)[1][0]} with {killers.most_common(2)[1][1]}."
        },
        {
            "q": "What was the shortest-lived AI product?",
            "a": f"{shortest['name']} lasted just {format_lifespan_long(shortest_days)}. {shortest['description']}"
        },
        {
            "q": "What AI products were most recently discontinued?",
            "a": f"The most recent casualties include: {recent_list}."
        },
        {
            "q": "How many AI products have been shut down?",
            "a": f"We track {total} discontinued AI products across {types.get('model', 0)} deprecated models, {types.get('app', 0)} killed apps, {types.get('service', 0)} ended services, {types.get('startup', 0)} failed startups, and {types.get('hardware', 0)} dead hardware products."
        },
        {
            "q": "What was the OpenAI AI Text Classifier and why was it discontinued?",
            "a": "OpenAI's AI Text Classifier was a tool launched in January 2023 to detect AI-generated text. It was pulled in July 2023 after just 6 months because it could only correctly identify 26% of AI-written text while falsely flagging 9% of human writing."
        },
    ]

    faq_schema = {
        "@context": "https://schema.org",
        "@type": "FAQPage",
        "mainEntity": [
            {
                "@type": "Question",
                "name": f["q"],
                "acceptedAnswer": {
                    "@type": "Answer",
                    "text": re.sub(r"<[^>]+>", "", f["a"]),
                },
            }
            for f in faqs
        ],
    }

    faq_html_items = "\n".join(
        f'''<details class="faq-item">
  <summary><h3>{esc(f["q"])}</h3></summary>
  <div class="faq-answer">
    <p>{f["a"] if "<a " in f["a"] else esc(f["a"])}</p>
  </div>
</details>'''
        for f in faqs
    )

    return faq_schema, faq_html_items


def build_rss(items):
    """Build an RSS 2.0 feed sorted by most recently ADDED (so backfilled older deaths still surface)."""
    sorted_items = sorted(items, key=lambda i: (i.get("dateAdded") or i["dateClose"], i["dateClose"]), reverse=True)[:30]
    today = datetime.strptime(max(lm(["graveyard.json"]), lm(["layoffs.json"]), lm(["coming-soon.json"])), "%Y-%m-%d").strftime("%a, %d %b %Y 00:00:00 +0000")

    rss_items = []
    for item in sorted_items:
        slug = slugify(item["name"])
        pub_date = datetime.strptime(item.get("dateAdded") or item["dateClose"], "%Y-%m-%d").strftime(
            "%a, %d %b %Y 00:00:00 +0000"
        )
        url = product_url(item)
        rss_items.append(
            f"""    <item>
      <title>{esc(item["name"])}: {esc(killer_label(item["killedBy"]))} ({item["dateClose"]})</title>
      <link>{url}</link>
      <guid isPermaLink="true">{url}</guid>
      <pubDate>{pub_date}</pubDate>
      <description>{esc(item["description"])}</description>
      <category>{esc(item["type"])}</category>
    </item>"""
        )

    return f'''<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0" xmlns:atom="http://www.w3.org/2005/Atom">
  <channel>
    <title>Killed by AI: The AI Graveyard</title>
    <link>{SITE_URL}</link>
    <description>A digital cemetery for discontinued AI models, apps, startups, and hardware.</description>
    <language>en-us</language>
    <lastBuildDate>{today}</lastBuildDate>
    <atom:link href="{SITE_URL}feed.xml" rel="self" type="application/rss+xml"/>
{chr(10).join(rss_items)}
  </channel>
</rss>
'''


def build_killer_leaderboard(items):
    from collections import Counter
    killers = Counter(i["killedBy"] for i in items)
    top10 = killers.most_common(6)
    max_count = top10[0][1] if top10 else 1
    rows = []
    for killer, count in top10:
        pct = count / max_count * 100
        rows.append(
            f'<a class="lb-row" href="/killed-by/{killer_slug(killer)}/" data-killer="{esc(killer.lower())}" title="Filter the graveyard to {esc(killer)}; open the link for the full page">'
            f'<span class="lb-name">{esc(killer)}</span>'
            f'<span class="lb-bar-wrap"><span class="lb-bar" style="width:{pct}%"></span></span>'
            f'<span class="lb-count">{count}</span>'
            f'</a>'
        )
    return "\n".join(rows)


def stat_year(dates, minimum, now=None):
    """The year that year-based statistics describe: the current one once it has `minimum` entries, else the last one.

    Without this, every January the pages announce "0 in 2027", "Down 100%" and an empty top list."""
    now = now or datetime.utcnow()
    return now.year if sum(1 for d in dates if d[:4] == str(now.year)) >= minimum else now.year - 1


STAT_MIN_DEATHS, STAT_MIN_LAYOFFS, STAT_MIN_FUNDED = 10, 5, 3   # entries a new year needs before its figures are shown


def build_pace(items):
    from collections import Counter
    years = Counter(int(year(i["dateClose"])) for i in items)
    now = datetime.utcnow()
    current_year = now.year
    shown = stat_year([i["dateClose"] for i in items], STAT_MIN_DEATHS, now)
    if shown != current_year:   # a finished year has a monthly average and nothing left to project
        return shown, years.get(shown, 0), round(years.get(shown, 0) / 12, 1), None
    kills_this_year = years.get(current_year, 0)
    # Scale by elapsed days, not whole calendar months (Oct 7 is not 10/12 of the year). The floor keeps an
    # early-January rebuild from extrapolating one death into hundreds.
    days_in_year = 366 if calendar.isleap(current_year) else 365
    elapsed = max(now.timetuple().tm_yday, 31)
    per_day = kills_this_year / elapsed
    pace_per_month = round(per_day * days_in_year / 12, 1)
    projected = max(kills_this_year, round(per_day * days_in_year))
    return current_year, kills_this_year, pace_per_month, projected


def build_stats(items):
    """Compute summary statistics for the stats ribbon."""
    from collections import Counter
    total = len(items)
    lifespans = [days_between(i["dateOpen"], i["dateClose"]) for i in items]
    avg_lifespan = sum(lifespans) // total if total else 0

    killers = Counter(i["killedBy"] for i in items)
    top_killer, top_killer_count = killers.most_common(1)[0]

    shortest = min(items, key=lambda i: days_between(i["dateOpen"], i["dateClose"]))
    shortest_days = days_between(shortest["dateOpen"], shortest["dateClose"])

    return {
        "avg_lifespan": format_lifespan(avg_lifespan),
        "top_killer": top_killer,
        "top_killer_count": top_killer_count,
        "shortest_name": shortest["name"],
        "shortest_days": format_lifespan(shortest_days),
    }


def build_timeline(items):
    """Render a bar chart of kills per year (last 5 years only)."""
    from collections import Counter
    current_year = datetime.utcnow().year
    years = Counter(int(year(item["dateClose"])) for item in items)
    if not years.get(current_year):   # no empty column for a year that has only just started
        current_year -= 1
    min_y = current_year - 4
    max_y = current_year
    max_count = max(years.get(y, 0) for y in range(min_y, max_y + 1))

    bars = []
    for y in range(min_y, max_y + 1):
        count = years.get(y, 0)
        height_pct = (count / max_count * 100) if max_count else 0
        bars.append(
            f'<button class="bar" data-year="{y}" '   # name comes from the visible text: "3 killed in 2022"
            f'style="--bar-height: {height_pct}%;">'
            f'<span class="bar-count">{count}<span class="sr-only"> killed in</span></span>'
            f'<span class="bar-track"><span class="bar-fill"></span></span>'
            f'<span class="bar-label">{y}</span>'
            f'</button>'
        )
    return "\n".join(bars), min_y, max_y, max_count


VALID_DEATH_TYPES = {
    "model-upgrade", "product-killed", "startup-failed",
    "acqui-hired", "feature-removed", "hardware-failed",
}
VALID_TYPES = {"app", "model", "service", "startup", "hardware"}
GRAVEYARD_REQUIRED = (
    "name", "slug", "dateOpen", "dateClose", "dateAdded", "description",
    "type", "causeOfDeath", "killedBy", "link",
)


def validate(data, ldata, cs_data):
    """Data hygiene checks. Returns a list of human-readable warnings.

    These encode the failure modes that have actually bitten this project:
    entries buried in the graveyard before they died, coming-soon items that
    quietly expired, and duplicate rows silently inflating the totals.
    """
    today = datetime.utcnow().strftime("%Y-%m-%d")
    warnings = []

    seen = set(); slugs = {}
    for item in data:
        name = item.get("name", "<unnamed>")
        if name in seen:
            warnings.append(f"graveyard: duplicate entry '{name}'")
        seen.add(name)
        s = item.get("slug") or slugify(name)   # the dead/<slug>/ directory the page is written to
        if s in slugs:
            warnings.append(f"graveyard: slug '{s}' used by both '{slugs[s]}' and '{name}'")
        slugs[s] = name
        if s != slugify(s):
            warnings.append(f"graveyard: '{name}' slug '{s}' is not URL-safe")

        for field in GRAVEYARD_REQUIRED:
            if not item.get(field):
                warnings.append(f"graveyard: '{name}' missing required field '{field}'")

        if item.get("dateClose", "") > today:
            warnings.append(
                f"graveyard: '{name}' dies {item['dateClose']} (future); "
                f"it belongs in coming-soon.json until then"
            )
        if item.get("dateOpen") and item.get("dateClose") and item["dateClose"] <= item["dateOpen"]:
            warnings.append(
                f"graveyard: '{name}' closes {item['dateClose']} on/before it opened {item['dateOpen']}"
            )
        if item.get("deathType") not in VALID_DEATH_TYPES:
            warnings.append(f"graveyard: '{name}' has invalid deathType '{item.get('deathType')}'")
        if item.get("type") not in VALID_TYPES:
            warnings.append(f"graveyard: '{name}' has invalid type '{item.get('type')}'")

    for item in data:   # an alias dir would overwrite a live product page with a redirect stub
        for old in item.get("aliases", []):
            if old in slugs:
                warnings.append(f"graveyard: alias '{old}' of '{item.get('name')}' is used by both a live page and a redirect")
    for old in RETIRED_REDIRECTS:
        if old in slugs:
            warnings.append(f"graveyard: retired slug '{old}' is used by a live page")

    graveyard_names = {i.get("name", "").lower() for i in data}
    for item in cs_data:
        name = item.get("name", "<unnamed>")
        if item.get("dateShutdown", "") < today and not still_alive(item):
            warnings.append(
                f"coming-soon: '{name}' died {item['dateShutdown']}; move it to graveyard.json"
                + (f" (aliveAsOf {item['aliveAsOf']} is more than 14 days old: re-verify)" if item.get("aliveAsOf") else "")
            )
        if name.lower() in graveyard_names:
            warnings.append(f"coming-soon: '{name}' is already in the graveyard; remove one")
        elif not item.get("graveyardSlug") and not item.get("notInGraveyard"):
            # renamed duplicates: whole slug words in either direction ('Nano Banana' vs 'google-gemini-…-nano-banana')
            b = f"-{slugify(name)}-"
            hits = [g for g in slugs if b in f"-{g}-" or f"-{g}-" in b]
            if hits:
                warnings.append(f"coming-soon: '{name}' looks like graveyard entr{'y' if len(hits) == 1 else 'ies'} {', '.join(hits)}; "
                                f"remove one, or set graveyardSlug (related tombstone) / notInGraveyard: true")
        if item.get("graveyardSlug") and item["graveyardSlug"] not in slugs:
            warnings.append(f"coming-soon: '{name}' graveyardSlug '{item['graveyardSlug']}' matches no tombstone (would publish a 404 link)")

    layoff_keys = set(); anchors = {}
    for item in ldata:
        key = (item.get("company"), item.get("date"))
        if key in layoff_keys:
            warnings.append(
                f"layoffs: duplicate '{item.get('company')}' on {item.get('date')} (inflates the job total)"
            )
        layoff_keys.add(key)
        a = slugify(item.get("company", ""))
        if a in anchors:
            warnings.append(f"layoffs: '{anchors[a]}' and '{item.get('company')}' share the anchor #{a}; "
                            f"label the repeat with its year, e.g. '{company_key(item.get('company', ''))} ({item.get('date', '')[:4]})'")
        anchors[a] = item.get("company")

    return warnings


# Warnings that mean the published site would be wrong (duplicate pages/ids, a death in the future): fail the build.
HARD_WARNING = re.compile(r"duplicate|used by both|\(future\)|already in the graveyard|share the anchor")


RETIRED_TOMBSTONES = {  # slug -> coming-soon.json name it now redirects to
    "google-gemini-2-5-flash-image-nano-banana": 'Google Gemini 2.5 Flash Image ("Nano Banana")',
}

# Tombstones removed because the product never died, and that no other entry covers.
# Their URLs get Google clicks, so each keeps a redirect stub to a related page (path under SITE_URL).
RETIRED_REDIRECTS = {
    "jasper-ai-original-platform": "guides/why-ai-products-die/",
    "siri-classic": "guides/why-ai-products-die/",
    "writer-gpt-wrapper-era": "guides/why-ai-products-die/",
    "amazon-alexa-original-ai": "guides/why-ai-products-die/",
    "adobe-animate": "guides/why-ai-products-die/",          # maintenance mode, never shut down
    "rabbit-r1": "guides/when-an-ai-app-shuts-down/",        # production ended, the device still works
}

REDIRECT_STUB = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>Redirecting to {target}</title>
<link rel="canonical" href="{target}">
<meta name="robots" content="noindex, follow">
<meta http-equiv="refresh" content="0; url={target}">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<meta name="color-scheme" content="dark">
<style>body{{margin:0;padding:2.5rem 1.5rem;background:#09090b;color:#a1a1aa;font:1rem/1.6 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,"Helvetica Neue",Arial,sans-serif}}a{{color:#f4f4f5;text-underline-offset:3px;overflow-wrap:anywhere}}</style>
<script>location.replace("{target}" + location.search + location.hash);</script>
</head>
<body><p>This page has moved to <a href="{target}">{target}</a>.</p></body>
</html>
"""


def publish(slug, html):
    """Write a page at /slug/ and leave a redirect stub at the legacy /slug.html.

    GitHub Pages serves any .html file at both /slug and /slug.html, which is
    duplicate content we cannot fix server-side (no .htaccess, no _redirects).
    Serving the real page from a directory gives one canonical URL, and the
    stub collapses the old extension onto it.
    """
    d = ROOT / slug
    d.mkdir(exist_ok=True)
    (d / "index.html").write_text(html)
    (ROOT / f"{slug}.html").write_text(REDIRECT_STUB.format(target=f"{SITE_URL}{slug}/"))


def build_breadcrumb(name, slug):  # noqa
    """BreadcrumbList so Google shows Home > Section instead of a bare URL."""
    return {
        "@context": "https://schema.org",
        "@type": "BreadcrumbList",
        "itemListElement": [
            {"@type": "ListItem", "position": 1, "name": "Killed by AI", "item": SITE_URL},
            {"@type": "ListItem", "position": 2, "name": name, "item": f"{SITE_URL}{slug}/"},
        ],
    }


def build_layoffs_jsonld(ldata):
    """Dataset + ItemList for the layoffs page."""
    total = sum(l["jobs"] for l in ldata)
    items = [
        {
            "@type": "ListItem",
            "position": i,
            "item": {
                "@type": "Thing",
                "name": f'{l["company"]}: {l["jobs"]:,} jobs cut',
                "url": SITE_URL + "layoffs/#" + slugify(l["company"]),
                "description": l["description"],
                "additionalProperty": [
                    {"@type": "PropertyValue", "name": "Jobs cut", "value": l["jobs"]},
                    {"@type": "PropertyValue", "name": "Date announced", "value": l["date"]},
                    {"@type": "PropertyValue", "name": "Roles affected", "value": l["roles"]},
                ],
            },
        }
        for i, l in enumerate(sorted(ldata, key=lambda x: -x["jobs"]), 1)
    ]
    return {
        "@context": "https://schema.org",
        "@graph": [
            {
                "@type": "Dataset",
                "@id": SITE_URL + "api/#layoffs",
                "name": "AI-Attributed Layoffs Tracker",
                "description": (
                    f"{total:,} jobs cut in {len(ldata)} layoffs at {len({company_key(l['company']) for l in ldata})} companies that explicitly cited AI, "
                    "automation, or an AI-first strategy as a reason."
                ),
                "url": SITE_URL + "layoffs/",
                "keywords": "AI layoffs, jobs killed by AI, AI job cuts, automation layoffs, AI unemployment",
                "isAccessibleForFree": True,
                "dateModified": lm(["layoffs.json"]),
                "creator": PERSON_REF,
                "distribution": {
                    "@type": "DataDownload",
                    "encodingFormat": "application/json",
                    "contentUrl": SITE_URL + "layoffs.json",
                },
            },
            webpage_node(SITE_URL + "layoffs/", "AI Layoffs Tracker", f"{total:,} jobs cut by AI at {len({company_key(l['company']) for l in ldata})} companies.", lm(["layoffs.json", "layoffs-template.html"]), {"@type": "CollectionPage"}),
            {"@type": "ItemList", "numberOfItems": len(ldata), "itemListElement": items},
        ],
    }


def build_coming_soon_jsonld(cs_data):
    """ItemList of scheduled shutdowns, each with its announced death date."""
    items = [
        {
            "@type": "ListItem",
            "position": i,
            "item": {
                "@type": "Thing",
                "name": c["name"],
                "url": SITE_URL + "coming-soon/#" + slugify(c["name"]),
                "description": c["description"],
                "additionalProperty": [
                    {"@type": "PropertyValue", "name": "Shutdown date", "value": c["dateShutdown"]},
                    {"@type": "PropertyValue", "name": "Announced", "value": c["dateAnnounced"]},
                    {"@type": "PropertyValue", "name": "Replacement", "value": c["replacement"]},
                    {"@type": "PropertyValue", "name": "Killed by", "value": c["killedBy"]},
                ],
            },
        }
        for i, c in enumerate(sorted(cs_data, key=lambda x: x["dateShutdown"]), 1)
    ]
    return {
        "@context": "https://schema.org",
        "@graph": [
            {
                "@type": "Dataset",
                "@id": SITE_URL + "api/#coming-soon",
                "name": "Upcoming AI Product Shutdowns",
                "description": f"{len(cs_data)} AI products and models with publicly confirmed shutdown dates.",
                "url": SITE_URL + "coming-soon/",
                "keywords": "AI deprecation schedule, upcoming AI shutdowns, model retirement dates, AI sunset",
                "isAccessibleForFree": True,
                "dateModified": lm(["coming-soon.json"]),
                "creator": PERSON_REF,
                "distribution": {
                    "@type": "DataDownload",
                    "encodingFormat": "application/json",
                    "contentUrl": SITE_URL + "coming-soon.json",
                },
            },
            webpage_node(SITE_URL + "coming-soon/", "Upcoming AI Shutdowns & Model Deprecation Dates", f"{len(cs_data)} AI products with confirmed shutdown dates.", lm(["coming-soon.json", "coming-soon-template.html"]), {"@type": "CollectionPage"}),
            {"@type": "ItemList", "numberOfItems": len(cs_data), "itemListElement": items},
        ],
    }


def build_funding_jsonld(funded, total_b):
    """Dataset for the funding page."""
    return {
        "@context": "https://schema.org",
        "@type": "Dataset",
        "@id": SITE_URL + "api/#funding",
        "isBasedOn": SITE_URL + "api/",  # plain URL: a typed Dataset stub here is validated by Google as a second, incomplete Dataset
        "name": "Funding Burned by Failed AI Companies",
        "description": (
            f"${total_b} billion raised (venture, corporate and strategic funding) by {len(funded)} AI startups that shut down, "
            "were acqui-hired into oblivion, or ran out of money."
        ),
        "url": SITE_URL + "funding/",
        "keywords": "failed AI startups, AI startup failures, AI funding burned, AI bubble, failed self-driving companies, wasted venture capital",
        "isAccessibleForFree": True,
        "dateModified": lm(["graveyard.json"]),
        "creator": PERSON_REF,
        "distribution": {
            "@type": "DataDownload",
            "encodingFormat": "application/json",
            "contentUrl": SITE_URL + "graveyard.json",
        },
    }


def check_data(data):
    """Run validate() before anything is written, so a bad data commit fails without touching the built pages."""
    ldata = json.loads((ROOT / "layoffs.json").read_text()) if (ROOT / "layoffs.json").exists() else []
    cs_data = json.loads((ROOT / "coming-soon.json").read_text()) if (ROOT / "coming-soon.json").exists() else []
    warnings = validate(data, ldata, cs_data)
    if warnings:
        print(f"\n⚠️  {len(warnings)} data warning(s):")
        for w in warnings:
            print(f"   - {w}")
    else:
        print("✓ Data checks passed")
    hard = [w for w in warnings if HARD_WARNING.search(w)]
    if hard:
        print(f"\n✗ BUILD FAILED: {len(hard)} data error(s) would publish duplicate or premature pages; fix the data first.")
        raise SystemExit(1)
    # A scheduled death that is two weeks past its date and still has no tombstone is a content bug, not a warning.
    cutoff = (datetime.utcnow() - __import__("datetime").timedelta(days=14)).strftime("%Y-%m-%d")
    stale = [c["name"] for c in cs_data if c.get("dateShutdown", "") < cutoff and not still_alive(c)]
    if stale:
        print(f"\n✗ BUILD FAILED: {len(stale)} coming-soon entr{'y is' if len(stale)==1 else 'ies are'} 14+ days past shutdown; migrate to graveyard.json: {', '.join(stale)}")
        raise SystemExit(1)


def still_alive(item):
    """A coming-soon entry whose announced date passed but which was checked and found still running.

    "aliveAsOf" is the date of that check. It only counts for 14 days, so an overdue entry has to be
    re-verified (or buried) regularly instead of sitting on the page indefinitely.
    """
    checked = item.get("aliveAsOf", "")
    cutoff = (datetime.utcnow() - __import__("datetime").timedelta(days=14)).strftime("%Y-%m-%d")
    return bool(checked) and checked >= cutoff and checked > item.get("dateShutdown", "")


# ---------- /guides/: long-form analysis and how-to pages built from the data ----------
GUIDES = [
    ("why-ai-products-die", "Why AI products die",
     "What {n} dated AI shutdowns show about how long AI products last, what kills them, and who does the killing."),
    ("model-deprecation-checklist", "How to survive an AI model deprecation",
     "A checklist for teams that build on AI model APIs, with real notice periods from {cs} announced shutdowns."),
    ("when-an-ai-app-shuts-down", "What to do when an AI tool you use shuts down",
     "Practical steps for users of a dying AI app or service: what to save, how much time you usually get, and where to go next."),
]


def _tbl(head, rows, num_cols=(), stack=None):
    """stack: on a phone each row becomes a block under its first cell. "rows" puts every other cell on its own line,
    "line" joins them on one line with dots."""
    cls = lambda k: ' class="num"' if k in num_cols else ""
    th = "".join(f'<th scope="col"{cls(k)}>{h}</th>' for k, h in enumerate(head))
    trs = "".join("<tr>" + "".join(f"<td{cls(k)}>{c}</td>" for k, c in enumerate(r)) + "</tr>" for r in rows)
    tcls = f' class="stack stack-{stack}"' if stack else ""
    return f'<div class="scroll"><table{tcls}><thead><tr>{th}</tr></thead><tbody>{trs}</tbody></table></div>'


def _guide_why(data, cs_data, killer_counts):
    import statistics
    from collections import Counter, defaultdict
    life = lambda o: days_between(o["dateOpen"], o["dateClose"])
    L = lambda xs: format_lifespan_long(int(statistics.median(xs)))
    link = lambda o: f'<a href="{product_url(o)}">{esc(o["name"])}</a>'
    n = len(data); lives = [life(o) for o in data]
    under1 = sum(1 for x in lives if x < 365); under6 = sum(1 for x in lives if x < 183)
    pct = lambda k: round(100 * k / n)
    by_type = defaultdict(list); by_cause = defaultdict(list); by_dt = defaultdict(list)
    for o in data:
        by_type[o["type"]].append(o); by_cause[o["causeOfDeath"]].append(o); by_dt[o.get("deathType", "")].append(o)
    years = Counter(o["dateClose"][:4] for o in data)
    this_year = max(years, key=lambda y: years[y])   # the peak year, not the newest: one January death must not take its place
    models = by_type.get("model", []); startups = by_type.get("startup", [])
    killers = [(k, c) for k, c in killer_counts.most_common() if k not in KILLER_PROSE][:8]
    top_causes = sorted(by_cause.items(), key=lambda kv: (-len(kv[1]), kv[0]))[:10]
    shortest = sorted(data, key=life)[:5]; longest = sorted(data, key=life, reverse=True)[:5]
    funded = [o for o in data if o.get("fundingM")]
    big3 = [k for k in ("OpenAI", "Google", "Microsoft", "Anthropic") if k in killer_counts]
    big3_n = sum(killer_counts[k] for k in big3)
    buckets = [("Under 6 months", 0, 183), ("6 to 12 months", 183, 365), ("1 to 2 years", 365, 730), ("2 to 5 years", 730, 1826), ("5 years or more", 1826, 10**6)]
    bucket_rows = [(b, sum(1 for x in lives if lo <= x < hi), f"{round(100 * sum(1 for x in lives if lo <= x < hi) / n)}%") for b, lo, hi in buckets]
    type_rows = [(TYPE_LABEL.get(t, t), len(v), L([life(o) for o in v])) for t, v in sorted(by_type.items(), key=lambda kv: -len(kv[1]))]
    cause_rows = [(esc(sc_label(c)), len(v), L([life(o) for o in v])) for c, v in top_causes]
    killer_rows = [(f'<a href="/killed-by/{killer_slug(k)}/">{esc(k)}</a>' if c >= 2 else esc(k), c, L([life(o) for o in data if o["killedBy"] == k])) for k, c in killers]
    year_rows = [(y, years[y]) for y in sorted(years) if int(y) >= 2022]
    model_share = round(100 * len(models) / n)
    deprec = len(by_dt.get("model-upgrade", []))
    body = f"""
<p class="lede">Killed by AI records {n} AI products that were launched and then shut down, retired, sold for parts or bricked. Each one has a launch date, a death date, a cause and a source. Taken together, they show how long the industry keeps the things it ships, and why it stops.</p>
<ul class="short">
<li>The median AI product in the graveyard lived {L(lives)}. {pct(under1)}% were gone within a year, {pct(under6)}% within six months.</li>
<li>Models are the most common casualty ({len(models)} of {n}) and the shortest-lived, at {L([life(o) for o in models])} on median.</li>
<li>{len(by_dt.get('model-upgrade', []))} deaths were models retired for a successor. Routine for the vendor, a forced migration for everyone who built on them.</li>
<li>{', '.join(big3[:-1])} and {big3[-1]} account for {big3_n} of the {n} deaths between them.</li>
<li>{years[this_year]} deaths are dated {this_year}, more than in any other year recorded here.</li>
</ul>

<h2 id="lifespan">How long AI products live</h2>
<p>Measured from public launch to shutdown, the median tombstone lasted {L(lives)}. The average is longer, {format_lifespan_long(int(statistics.mean(lives)))}, because a handful of old products that were killed to make room for AI pull it up. The median is the better guide to what happens to a typical AI launch.</p>
{_tbl(["Lifespan", "Products", "Share"], bucket_rows, (1, 2))}
<p>The shortest lives were measured in days: {', '.join(f'{link(o)} ({format_lifespan_long(life(o))}, {lc_label(o["causeOfDeath"])})' for o in shortest[:3])}. At the other end, the longest-lived entries are products that predate the generative-AI boom and were retired as their owners turned to AI, such as {', '.join(link(o) for o in longest[:3])}.</p>

<h2 id="types">Models die young, startups last longest</h2>
{_tbl(["Type", "Products", "Median lifespan"], type_rows, (1,))}
<p>Models make up {model_share}% of the graveyard and have the shortest median life. That is not because they fail. A model is usually retired because a better one replaced it, and vendors now ship new versions every few months. The cost of that pace lands on developers, who have to re-test prompts, re-run evaluations and re-check outputs every time a version they depend on is withdrawn. The <a href="/guides/model-deprecation-checklist/">model deprecation checklist</a> covers how to plan for it.</p>
<p>Startups show the opposite pattern. Their median life of {L([life(o) for o in startups])} counts the company from launch to closure, and many of them had raised serious money first: {len(funded)} entries in the graveyard disclosed funding, ${sum(o['fundingM'] for o in funded) / 1000:.1f}B in total. The <a href="/funding/">failed AI startups page</a> breaks that down.</p>

<h2 id="causes">What kills AI products</h2>
<p>Every tombstone records one cause of death. The ten most common:</p>
{_tbl(["Cause of death", "Deaths", "Median lifespan"], cause_rows, (1,))}
<p>Three patterns stand out. First, deprecations and upgrades dominate: the industry kills its own products faster than the market does. Second, platforms absorb their add-ons: {len(by_cause.get('Feature Absorption', []))} tools died when a larger product added the same capability for free, and the standalone version had nothing left to sell. Third, public backlash kills fastest of all. Products withdrawn after an outcry lasted a median of {L([life(o) for o in by_cause.get('Public Backlash', [])] or [0])}, because the decision is made under pressure rather than on a schedule.</p>

<h2 id="killers">Who does the killing</h2>
{_tbl(["Killer", "Deaths", "Median lifespan"], killer_rows, (1,))}
<p>The largest AI vendors are also the largest source of AI shutdowns. That follows from how many products they launch, and it does not mean they are careless. It does mean that building on a big vendor's product is not the same as building on something permanent. The <a href="/killed-by/">full list by killer</a> includes the market, regulators and the companies' own founders.</p>

<h2 id="years">Deaths by year</h2>
{_tbl(["Year", "Deaths recorded"], year_rows, (1,))}
<p>The graveyard started in March 2026, and the years before it are recorded less completely, so the jump in {this_year} is partly a matter of coverage. Even so, vendors now release models faster than before, and each release retires an older one. Shutdowns that are announced but have not happened yet are tracked on <a href="/coming-soon/">Dying soon</a>: there are {len(cs_data)} on the list today.</p>

<h2 id="method">How these figures are made</h2>
<p>Every number on this page is computed from the graveyard data each time the site is rebuilt, so it stays current as entries are added. Lifespan runs from the public launch date to the date the product stopped working for its users. What counts as a death, and how each entry is sourced and corrected, is set out on the <a href="/about/">about page</a>. The full dataset is available through the <a href="/api/">JSON API</a>.</p>
"""
    return body


def _guide_deprecation(data, cs_data, killer_counts):
    import statistics
    from collections import Counter
    life = lambda o: days_between(o["dateOpen"], o["dateClose"])
    notice = [(c, days_between(c["dateAnnounced"], c["dateShutdown"])) for c in cs_data if c.get("dateAnnounced") and c.get("dateShutdown")]
    nd = sorted(d for _, d in notice)
    models = [o for o in data if o.get("deathType") == "model-upgrade"]
    under = lambda k: sum(1 for d in nd if d < k)
    vend = Counter(c["killedBy"] for c, _ in notice).most_common(6)
    shortest = sorted(notice, key=lambda x: x[1])[:3]
    with_repl = sum(1 for c, _ in notice if c.get("replacement"))
    notice_block = ""
    if nd:
        notice_block = f"""
<h2 id="notice">How much notice you get</h2>
<p>The <a href="/coming-soon/">Dying soon</a> page tracks {len(cs_data)} announced shutdowns that have not happened yet. For the {len(nd)} with both an announcement date and a shutdown date, the median notice period is {format_lifespan_long(int(statistics.median(nd)))}. {under(90)} of them gave less than 90 days, and the shortest gave {nd[0]} days.</p>
{_tbl(["Vendor", "Announced shutdowns"], [(esc(k), v) for k, v in vend], (1,))}
<p>The shortest deadlines on the list today belong to {', '.join(f'{esc(c["name"])} ({d} days from announcement to shutdown)' for c, d in shortest)}. Three months is roughly what a small team needs to swap a model, re-run its evaluations and ship. Anything shorter turns a routine change into an emergency, which is why the steps below are about being ready before the notice arrives.</p>
<p>{'All ' + str(len(notice)) if with_repl == len(notice) else str(with_repl) + ' of the ' + str(len(notice))} announcements name a replacement. The vendor's suggested successor is the cheapest path, but it is not automatically the right one: it may cost more, behave differently or be on its own short schedule.</p>"""
    body = f"""
<p class="lede">If your product calls an AI model through an API, that model will be retired. The graveyard lists {len(models)} models that were withdrawn in favour of a successor, and they lasted {format_lifespan_long(int(statistics.median([life(o) for o in models])))} on median. This guide is a checklist for making the next retirement a planned task instead of an outage.</p>
{notice_block}

<h2 id="before">Before a deprecation is announced</h2>
<ol>
<li><b>List every model you call.</b> Search your code, configuration and prompt files for model identifiers, including ones used only in batch jobs, evaluations and internal tools. The model nobody remembers is the one that breaks.</li>
<li><b>Pin dated versions in production.</b> Most vendors offer both a moving alias, which silently points at newer versions, and dated snapshots, which stay fixed until they are retired. A pinned version will not change under you, but it does have an end date, so record it.</li>
<li><b>Keep the model name in one place.</b> Read it from configuration rather than hard-coding it across the codebase, and wrap calls to the vendor in a thin layer of your own. Swapping a model then becomes a config change plus a test run.</li>
<li><b>Build an evaluation set.</b> Fifty to a few hundred real inputs with the outputs you consider correct is enough to tell whether a replacement model is better, worse or just different. Without one, every migration is a guess.</li>
<li><b>Subscribe to the deprecation pages.</b> The major vendors publish model deprecation schedules in their documentation, and send notices to account owners by email. Make sure that email reaches someone who will act on it. The <a href="/deprecations.ics">shutdown calendar</a> and <a href="/feed.xml">RSS feed</a> on this site collect announced dates in one place.</li>
<li><b>Know your fallback.</b> Decide in advance which model, ideally from a different vendor, you would move to if your current one disappeared at short notice. Test it once so you know what changes.</li>
</ol>

<h2 id="after">When the notice arrives</h2>
<ol>
<li><b>Put the date in the calendar with a buffer.</b> Plan to finish at least two weeks before the shutdown, so there is time to roll back if the new model misbehaves in production.</li>
<li><b>Run your evaluation set against the suggested replacement and one alternative.</b> Compare latency and cost per request as well as quality, because a successor model is often priced differently.</li>
<li><b>Re-tune prompts rather than copying them.</b> Prompts written for one model often over- or under-steer the next. Check output format, refusals and length in particular, since those are what downstream code depends on.</li>
<li><b>Check everything that stores model output.</b> If you saved embeddings, they usually cannot be mixed with embeddings from a new model. Plan to re-embed, and budget for it.</li>
<li><b>Roll out gradually.</b> Send a share of traffic to the new model, compare, then switch. Keep the old one available until the vendor turns it off, so you can roll back.</li>
<li><b>Tell your users if behaviour changes.</b> A model swap can change tone, accuracy or speed in ways users notice. A short note avoids support tickets.</li>
</ol>

<h2 id="contracts">For teams that buy AI products</h2>
<p>The same risk applies one level up. When you depend on an AI app or platform rather than a raw model, ask the vendor how much notice they give before retiring a feature or a plan, whether you can export your data in a usable format, and what happens to your data after shutdown. Of the announced shutdowns tracked here, {under(90)} give less than 90 days of notice. <a href="/guides/when-an-ai-app-shuts-down/">What to do when an AI tool you use shuts down</a> covers the user side.</p>

<h2 id="track">Keep track</h2>
<p>Every announced AI shutdown with a date goes on <a href="/coming-soon/">Dying soon</a>, and <a href="/migrate/">What to migrate to</a> lists the replacement each vendor named. When a date passes, the entry moves to the <a href="/">graveyard</a>.</p>
"""
    return body


def _guide_user(data, cs_data, killer_counts):
    import statistics
    life = lambda o: days_between(o["dateOpen"], o["dateClose"])
    apps = [o for o in data if o["type"] in ("app", "service", "hardware")]
    coll = [o for o in data if o.get("collateral")]
    repl = [o for o in data if o.get("replacement")]
    hw = [o for o in data if o["type"] == "hardware"]
    link = lambda o: f'<a href="{product_url(o)}">{esc(o["name"])}</a>'
    ex = sorted(coll, key=lambda o: o["dateClose"], reverse=True)[:4]
    hw_para = (f"<p>Hardware is a special case. The graveyard lists {len(hw)} AI devices, and a device that depends on its maker's "
               "servers can stop working entirely when those servers are switched off. Before buying AI hardware, check whether it does "
               "anything useful offline.</p>") if hw else ""
    body = f"""
<p class="lede">AI apps and services close often. The graveyard records {len(apps)} apps, services and devices that were shut down, and on median they lasted {format_lifespan_long(int(statistics.median([life(o) for o in apps])))}. If one you rely on announces its end, this is what to do, roughly in order.</p>

<h2 id="first">In the first week</h2>
<ol>
<li><b>Find the exact date and what stops working.</b> Shutdowns often happen in stages: new signups close first, then features are removed, then the service goes read-only, then it is deleted. Read the announcement and the help page for each stage's date.</li>
<li><b>Export everything you want to keep.</b> Look for an export or download option in the settings: chat history, generated images, documents, custom instructions, prompts you saved. Download it now rather than on the last day, in case the export tool is switched off before the product is.</li>
<li><b>Check that the export is usable.</b> Open the files. A JSON dump of your chats is complete but hard to read; copy anything you need regularly into a normal document.</li>
<li><b>Cancel or check your subscription.</b> Many services stop billing automatically, but not all do, and annual plans are not always refunded pro rata. Note the date your access ends against the date you were last charged.</li>
</ol>

<h2 id="collateral">What usually gets lost</h2>
<p>{len(coll)} tombstones record collateral damage: something users lost that the shutdown did not have to take with it. Recent examples include {', '.join(link(o) for o in ex)}. The common losses are conversation history that was not migrated to the successor product, custom bots or agents that could not be exported, integrations that stopped without warning, and paid credits that expired.</p>
{hw_para}

<h2 id="next">Choosing what to move to</h2>
<ul>
<li><b>Start with the vendor's own suggestion.</b> {len(repl)} tombstones name a replacement the vendor pointed users to, and <a href="/migrate/">What to migrate to</a> collects them with the deadline for each. It is often the easiest move, sometimes with an import tool.</li>
<li><b>Check the replacement's own health.</b> Look the product up in the <a href="/">graveyard</a> and on <a href="/coming-soon/">Dying soon</a>. A replacement that is itself scheduled for retirement only moves the problem a few months down the line.</li>
<li><b>Prefer tools that let you leave.</b> A product with a real export feature, open file formats or a documented API is less risky than one that keeps your work inside it.</li>
<li><b>Do not move everything at once.</b> Try the alternative on a small part of your work first, and keep your export until you are sure nothing is missing.</li>
</ul>

<h2 id="warning">Signs a tool might not last</h2>
<p>None of these is proof, but each shows up again and again in the graveyard's histories: months without an update, a feature that a much larger platform has just added for free, pricing that changes several times in a year, a founding team that has been hired away by a bigger company, and a vendor that is shipping a newer product doing the same job. The causes behind the graveyard's deaths are broken down in <a href="/guides/why-ai-products-die/#causes">Why AI products die</a>.</p>

<h2 id="alerts">Get warned early</h2>
<p>The <a href="/coming-soon/">Dying soon</a> page lists every announced AI shutdown with its date, and the <a href="/deprecations.ics">shutdown calendar</a> puts those dates into your own calendar app. The weekly <a href="/newsletter/">newsletter</a> sends new deaths and announcements by email.</p>
"""
    return body


def build_guides(data, cs_data, killer_counts):
    """Write /guides/ and its articles. Returns [(url, lastmod)] for the sitemap."""
    tpl = read_template("guide-template.html")
    modified = max(lm(["graveyard.json"]), lm(["coming-soon.json"]), lm(["guide-template.html"]))
    byline = (f'<p class="byline">By <a href="/about/">Patrik Rojan</a> · Updated <time datetime="{modified}">{fmt_date(modified)}</time> · '
              f'Figures computed from {len(data)} tombstones</p>')
    makers = {"why-ai-products-die": _guide_why, "model-deprecation-checklist": _guide_deprecation, "when-an-ai-app-shuts-down": _guide_user}
    hub_url = SITE_URL + "guides/"
    out_urls = []
    cards = []
    for slug, title, desc in GUIDES:
        desc = desc.format(n=len(data), cs=len(cs_data))
        url = f"{hub_url}{slug}/"
        body = makers[slug](data, cs_data, killer_counts)
        others = [(s, t) for s, t, _ in GUIDES if s != slug]
        body += ('<p class="next">More guides: ' + " · ".join(f'<a href="/guides/{s}/">{esc(t)}</a>' for s, t in others) + "</p>")
        ld = {"@context": "https://schema.org", "@graph": [
            {"@type": "BreadcrumbList", "itemListElement": [
                {"@type": "ListItem", "position": 1, "name": "Killed by AI", "item": SITE_URL},
                {"@type": "ListItem", "position": 2, "name": "Guides", "item": hub_url},
                {"@type": "ListItem", "position": 3, "name": title, "item": url}]},
            {"@type": "Article", "@id": url + "#article", "headline": title, "description": desc, "url": url,
             "mainEntityOfPage": url, "datePublished": GUIDES_PUBLISHED, "dateModified": modified, "author": PERSON_REF,
             "publisher": {"@type": "Organization", "name": "Killed by AI", "url": SITE_URL},
             "image": SITE_URL + "og-image.png", "inLanguage": "en"}]}
        page = tpl
        for k, v in {"{{TITLE}}": esc(f"{title} | Killed by AI"), "{{META_DESC}}": esc(desc), "{{URL}}": url, "{{OG_TYPE}}": "article",
                     "{{NAV}}": site_nav(None), "{{CRUMB}}": crumb_items(url, title, ("Guides", "/guides/")), "{{H1}}": esc(title),
                     "{{BYLINE}}": byline, "{{BODY}}": body, "{{FOOTER_LINKS}}": footer_links(),
                     "{{JSONLD}}": json.dumps(ld, indent=2, ensure_ascii=False)}.items():
            page = page.replace(k, v)
        d = ROOT / "guides" / slug; d.mkdir(parents=True, exist_ok=True)
        (d / "index.html").write_text(page)
        out_urls.append((url, modified))
        cards.append(f'<a class="card" href="/guides/{slug}/"><b>{esc(title)}</b><span>{esc(desc)}</span></a>')
    hub_title = "Guides and analysis"
    hub_desc = f"Long-form analysis of {len(data)} AI shutdowns and practical guides for developers and users of AI products that get retired."
    hub_body = (f'<p class="lede">The graveyard records what died. These guides explain the patterns behind those deaths and what to do '
                f"when a model or tool you depend on is next. Every figure in them is computed from the site's data "
                f'and updates when it does.</p>'
                f'<div class="cards">{"".join(cards)}</div>')
    hub_ld = {"@context": "https://schema.org", "@graph": [
        {"@type": "BreadcrumbList", "itemListElement": [
            {"@type": "ListItem", "position": 1, "name": "Killed by AI", "item": SITE_URL},
            {"@type": "ListItem", "position": 2, "name": "Guides", "item": hub_url}]},
        webpage_node(hub_url, hub_title, hub_desc, modified)]}
    page = tpl
    for k, v in {"{{TITLE}}": esc(f"{hub_title} | Killed by AI"), "{{META_DESC}}": esc(hub_desc), "{{URL}}": hub_url, "{{OG_TYPE}}": "website",
                 "{{NAV}}": site_nav(None), "{{CRUMB}}": crumb_items(hub_url, "Guides"), "{{H1}}": hub_title, "{{BYLINE}}": "",
                 "{{BODY}}": hub_body, "{{FOOTER_LINKS}}": footer_links(), "{{JSONLD}}": json.dumps(hub_ld, indent=2, ensure_ascii=False)}.items():
        page = page.replace(k, v)
    (ROOT / "guides").mkdir(exist_ok=True)
    (ROOT / "guides" / "index.html").write_text(page)
    print(f"Built guides/ with {len(GUIDES)} guides")
    return [(hub_url, modified)] + out_urls


# ---------- /report/<year>/: the annual "State of AI shutdowns" report, computed from the year's tombstones ----------
REPORT_YEAR = "2026"
REPORT_PUBLISHED = "2026-12-29"
# Killers folded into their parent for the "who" chart. Joint kills ("Google / Spotify") are left as they are.
REPORT_PARENT = {"Google Cloud": "Google", "Google Gemini": "Google", "GitHub / Microsoft": "Microsoft", "GitHub": "Microsoft", "AWS": "Amazon"}
REPORT_DEATH_PLAIN = {"model-upgrade": "Model retired for a successor", "product-killed": "Product shut down by its owner",
                      "feature-removed": "Feature or tier removed", "startup-failed": "Company failed",
                      "acqui-hired": "Team hired or bought, product closed", "hardware-failed": "Hardware discontinued"}
# What each vendor's own documentation promises before it retires a model. Checked by hand on REPORT_POLICY_CHECKED;
# these are quotes of policy pages, not computed, so re-check them before each edition.
REPORT_POLICY_CHECKED = "2026-12-29"
REPORT_POLICIES = [
    ("OpenAI", "At least 6 months for generally available models and at least 3 months for specialised variants and image models, unless safety or compliance needs a faster timeline. Preview models can be retired with much shorter notice, such as 2 weeks.",
     "https://developers.openai.com/api/docs/deprecations"),
    ("Anthropic", "At least 60 days before a publicly released model is retired.",
     "https://platform.claude.com/docs/en/about-claude/model-deprecations"),
    ("Google (Gemini API)", "States no notice period in days or months. The page lists the earliest possible shutdown date for each model.",
     "https://ai.google.dev/gemini-api/docs/deprecations"),
    ("Microsoft (Foundry Models)", "At least 60 days of notice for generally available models and at least 15 days for preview models.",
     "https://learn.microsoft.com/en-us/azure/foundry/openai/concepts/model-retirements"),
    ("Mistral", "6 months for generally available models, 1 month for Labs, public preview and third-party models.",
     "https://docs.mistral.ai/inference/model-lifecycle"),
]


def _report_csv(rows):
    import csv, io
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(["name", "type", "launched", "died", "lifespan_days", "death_type", "cause_of_death", "killed_by", "funding_usd_m", "source", "tombstone"])
    for o in rows:
        w.writerow([o["name"], o["type"], o["dateOpen"], o["dateClose"], days_between(o["dateOpen"], o["dateClose"]), o.get("deathType", ""),
                    o["causeOfDeath"], o["killedBy"], o.get("fundingM", ""), o["link"], product_url(o)])
    return buf.getvalue()


NA_NOTE = '<p class="src">n/a: fewer than three entries, so no median is given.</p>'


def build_report(data, ldata, cs_data):
    """Write /report/<year>/ and its CSV. Returns (url, lastmod) for the sitemap."""
    import statistics
    from collections import Counter, defaultdict
    Y = REPORT_YEAR
    url = f"{SITE_URL}report/{Y}/"
    life = lambda o: days_between(o["dateOpen"], o["dateClose"])
    med = lambda xs: format_lifespan_long(int(statistics.median(xs)))
    link = lambda o: f'<a href="{product_url(o)}">{esc(o["name"])}</a>'
    rows = sorted((o for o in data if o["dateClose"][:4] == Y), key=lambda o: o["dateClose"])
    n = len(rows)
    pct = lambda k, of=None: f"{round(100 * k / (of or n))}%"
    lives = [life(o) for o in rows]
    today = datetime.utcnow().strftime("%Y-%m-%d")
    open_year = today[:4] == Y                                   # the year is not over: say so on the page
    last_death = max(o["dateClose"] for o in rows)
    still_due = [c for c in cs_data if c["dateShutdown"][:4] == Y and c["dateShutdown"] >= today]
    modified = max(lm(["graveyard.json"]), lm(["layoffs.json"]), lm(["coming-soon.json"]), lm(["report-template.html"]), REPORT_PUBLISHED)

    by_type = defaultdict(list); by_dt = defaultdict(list); by_parent = defaultdict(list); by_cause = Counter()
    for o in rows:
        by_type[o["type"]].append(o); by_dt[o.get("deathType", "")].append(o)
        by_parent[REPORT_PARENT.get(o["killedBy"], o["killedBy"])].append(o); by_cause[o["causeOfDeath"]] += 1
    models = by_type.get("model", []); startups = by_type.get("startup", [])
    non_models = [o for o in rows if o["type"] != "model"]
    months = Counter(o["dateClose"][5:7] for o in rows)
    MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
    month_items = [(MONTHS[i], months.get(f"{i + 1:02d}", 0), months.get(f"{i + 1:02d}", 0)) for i in range(12)]
    late_added = sum(1 for o in rows if o.get("dateAdded", "")[:7] >= f"{Y}-08")
    h1 = sum(months.get(f"{m:02d}", 0) for m in range(1, 7)); h2 = n - h1
    peak_m = max(range(12), key=lambda i: month_items[i][1])
    MONTH_FULL = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"]

    vendors = [(k, v) for k, v in sorted(by_parent.items(), key=lambda kv: (-len(kv[1]), kv[0])) if k not in KILLER_PROSE]
    top = vendors[:8]
    top2 = vendors[:2]; top2_n = sum(len(v) for _, v in top2)
    top4_n = sum(len(v) for _, v in vendors[:4])
    single = sum(1 for _, v in by_parent.items() if len(v) == 1)
    vendor_rows = []
    for k, v in top:
        m = [life(o) for o in v if o["type"] == "model"]
        vendor_rows.append((esc(k), len(v), len(m), med(m) if len(m) >= 3 else "n/a"))

    buckets = [("Under 6 months", 0, 183), ("6 to 12 months", 183, 365), ("1 to 2 years", 365, 730), ("2 to 5 years", 730, 1826), ("5 years or more", 1826, 10**6)]
    bucket_rows = [(b, sum(1 for x in lives if lo <= x < hi)) for b, lo, hi in buckets]
    under1 = sum(1 for x in lives if x < 365); under2 = sum(1 for x in lives if x < 730)
    shortest = sorted(rows, key=life)[:3]
    oldest = sorted(rows, key=life, reverse=True)[:3]
    revived = [o for o in rows if is_revived(o)]

    money1 = lambda m: f"${m:,.1f}M".replace(".0M", "M") if m >= 1 else fmt_money_m(m)   # one decimal: 12.5 must not round to 12
    funded = sorted((o for o in rows if o.get("fundingM")), key=lambda o: -o["fundingM"])
    fund_total = sum(o["fundingM"] for o in funded)
    startup_rows = [(link(o), fmt_month(o["dateClose"]), esc(sc_label(o["causeOfDeath"])), format_lifespan_long(life(o)),
                     '<span class="m-only">funding </span>' + (money1(o["fundingM"]) if o.get("fundingM") else "not disclosed"))
                    for o in sorted(startups, key=lambda o: -(o.get("fundingM") or 0))]

    notice = sorted(((days_between(c["dateAnnounced"], c["dateShutdown"]), c) for c in cs_data if c.get("dateAnnounced") and c.get("dateShutdown")), key=lambda x: x[0])
    nd = [d for d, _ in notice]
    next_year = str(int(Y) + 1)
    due_next = [c for c in cs_data if c["dateShutdown"][:4] == next_year]
    due_vendor = Counter(REPORT_PARENT.get(c["killedBy"], c["killedBy"]).replace("Microsoft Azure", "Microsoft") for c in due_next).most_common(4)
    due_month = Counter(c["dateShutdown"][:7] for c in due_next)
    busiest_due = max(due_month.items(), key=lambda kv: kv[1]) if due_month else None
    soonest = sorted(due_next, key=lambda c: c["dateShutdown"])[:5]

    lay = [x for x in ldata if x["date"][:4] == Y]
    lay_jobs = sum(x.get("jobs") or 0 for x in lay)
    lay_top = sorted((x for x in lay if x.get("jobs")), key=lambda x: -x["jobs"])[:5]
    lay_months = Counter(x["date"][5:7] for x in lay)
    lay_peak = max(lay_months.items(), key=lambda kv: kv[1]) if lay_months else None

    type_bars = [(TYPE_LABEL.get(t, t) + "s" if t != "hardware" else "Hardware", len(v), f"{len(v)} · {pct(len(v))}", None)
                 for t, v in sorted(by_type.items(), key=lambda kv: -len(kv[1]))]
    type_rows = [(TYPE_LABEL.get(t, t), len(v), med([life(o) for o in v]) if len(v) >= 3 else "n/a") for t, v in sorted(by_type.items(), key=lambda kv: -len(kv[1]))]
    vendor_bars = [(k, len(v), f"{len(v)} · {pct(len(v))}", f"/killed-by/{killer_slug(k)}/" if (ROOT / "killed-by" / killer_slug(k)).is_dir() else None) for k, v in top]
    dt_bars = [(REPORT_DEATH_PLAIN.get(k, DEATH_LABEL.get(k, k)), len(v), f"{len(v)} · {pct(len(v))}", None) for k, v in sorted(by_dt.items(), key=lambda kv: -len(kv[1]))]
    cause_rows = [(esc(sc_label(c)), k) for c, k in by_cause.most_common(8)]
    absorbed = by_cause.get("Feature Absorption", 0)
    replaced_by_ai = [o for o in rows if o["causeOfDeath"] == "Replaced by AI"]
    backlash = [o for o in rows if o["causeOfDeath"] == "Public Backlash"]

    title = f"State of AI Shutdowns {Y}"
    desc = (f"{n} AI products, models and startups shut down in {Y}. The annual Killed by AI report: who killed them, why, how long they lived, "
            f"how much notice users got and what is scheduled to die in {next_year}.")
    signup = lambda uid: (f'<div class="signup"><p><b>Get the {next_year} edition by email.</b> Subscribers also get the weekly summary: which AI products died, '
                          f'which companies cut jobs and blamed AI, and what shuts down next.</p>{newsletter_form(uid, label=f"Email address for the weekly summary and the {next_year} report")}</div>') if NEWSLETTER_ENDPOINT else ""
    prelim = ""
    if open_year:
        due_txt = (f" {len(still_due)} more {'shutdown is' if len(still_due) == 1 else 'shutdowns are'} announced for the days left in {Y} "
                   f"({', '.join(esc(c['name']) for c in still_due)}), and the figures on this page update when they happen.") if still_due else ""
        prelim = (f'<p class="prelim">Preliminary edition. The data runs to <time datetime="{last_death}">{fmt_date(last_death)}</time>.{due_txt} '
                  f"The final {Y} figures are fixed in the first week of January {next_year}.</p>")

    tiles = "".join([
        dash_tile(n, f"AI shutdowns dated {Y}", f"{len(models)} models, {len(non_models)} products and companies"),
        dash_tile(med(lives), "Median lifespan", f"{pct(under2)} lived less than two years"),
        dash_tile(pct(top2_n), f"Killed by {top2[0][0]} or {top2[1][0]}", f"{top2_n} of {n} shutdowns"),
        dash_tile(len(by_dt.get("model-upgrade", [])), "Models retired for a successor", f"median life {med([life(o) for o in models])}"),
        dash_tile(fmt_money_m(fund_total), f"Raised by the companies behind {len(funded)} shutdowns", "entries with disclosed funding only"),
        dash_tile(len(due_next), f"Shutdowns already dated {next_year}", f"median notice {med(nd)}, all {len(nd)} announced shutdowns" if nd else ""),
    ])

    policy_rows = [(esc(v), esc(p), f'<a href="{u}" rel="noopener">{esc(v.split(" (")[0])} policy page</a>') for v, p, u in REPORT_POLICIES]
    body = f"""
<p class="lede">Killed by AI recorded {n} AI products, models and startups that shut down in {Y}: {len(models)} models switched off and {len(non_models)} apps, services{", startups and devices" if any(o["type"] == "hardware" for o in rows) else " and startups"}. The median one lived {med(lives)}. {top2[0][0]} and {top2[1][0]} were behind {top2_n} of the {n}.</p>
{prelim}
{signup("report-top")}
<div class="tiles">{tiles}</div>

<h2 id="findings">Key findings</h2>
<ul class="short">
<li>{len(by_dt.get("model-upgrade", []))} of the {n} shutdowns ({pct(len(by_dt.get("model-upgrade", [])))}) were models retired because a newer model replaced them. A retired model in the {Y} data lived {med([life(o) for o in models])} on median.</li>
<li>{top2[0][0]} ({len(top2[0][1])}) and {top2[1][0]} ({len(top2[1][1])}) ended {top2_n} AI products between them. The next {len(top) - 2} companies on the chart below ended {sum(len(v) for _, v in top[2:])} combined.</li>
<li>{h2} shutdowns fell in July to December against {h1} in January to June. {MONTH_FULL[peak_m]} was the busiest month, with {month_items[peak_m][1]}.</li>
<li>{len(startups)} startups closed, pivoted away from their product or were absorbed. The companies behind {len(funded)} of the year's shutdowns had disclosed funding, {fmt_money_m(fund_total)} between them.</li>
<li>{len(due_next)} more shutdowns already have a date in {next_year}{f", {busiest_due[1]} of them in {MONTH_FULL[int(busiest_due[0][5:7]) - 1]}" if busiest_due else ""}.</li>
</ul>

<h2 id="months">AI shutdowns by month in {Y}</h2>
<p>{n} shutdowns are dated {Y}, an average of {n / (12 if not open_year else max(1, int(today[5:7]))):.1f} a month. The second half of the year was {h2 / h1:.1f} times as busy as the first: {h2} deaths from July to December against {h1} from January to June.</p>
<figure>{dash_vbars(month_items)}<figcaption>AI shutdowns recorded by Killed by AI, by the month the product stopped working. {Y}, {n} entries.</figcaption></figure>
<p>Coverage explains part of that rise. The site launched in March {Y}, and {late_added} of the {n} entries ({pct(late_added)}) were added from August onwards, so routine model retirements from the first months of the year are recorded less completely than later ones. Vendors also retire models in batches, which concentrates deaths on a few dates: {Counter(o["dateClose"] for o in rows).most_common(1)[0][1]} entries share the busiest single day, {fmt_date(Counter(o["dateClose"] for o in rows).most_common(1)[0][0])}.</p>

<h2 id="types">What shut down: models, services, apps and startups</h2>
<p>Models were the largest group, at {len(models)} of {n}. A model entry can cover several model IDs that were retired together, so the number of individual API identifiers switched off in {Y} is higher than {len(models)}.</p>
<figure>{dash_hbars(type_bars)}<figcaption>Shutdowns in {Y} by type of product. Count and share of {n}.</figcaption></figure>
{_tbl(["Type", "Shutdowns", "Median lifespan"], type_rows, (1,))}
{NA_NOTE if any(r[-1] == "n/a" for r in type_rows) else ""}
<p>Startups lived longest before they closed, {med([life(o) for o in startups])} on median, because the clock runs from the company's launch. Models lived shortest. A model retired in {Y} had been available for {med([life(o) for o in models])} on median, and {sum(1 for o in models if life(o) < 183)} of the {len(models)} were withdrawn less than six months after launch.</p>

<h2 id="killers">Who shut down the most AI products in {Y}</h2>
<p>{top2[0][0]} and {top2[1][0]} account for {top2_n} of the {n} shutdowns ({pct(top2_n)}). The top four vendors account for {top4_n} ({pct(top4_n)}). Cloud arms and subsidiaries are counted with their parent here: Google includes Google Cloud, Microsoft includes GitHub, Amazon includes AWS.</p>
<figure>{dash_hbars(vendor_bars)}<figcaption>Shutdowns in {Y} by the company that ended the product. Count and share of {n}.</figcaption></figure>
{_tbl(["Vendor", "Shutdowns", "Of which models", "Median model lifespan"], vendor_rows, (1, 2))}
{NA_NOTE if any(r[-1] == "n/a" for r in vendor_rows) else ""}
<p>A high count is mostly a sign of how much a vendor ships. The count still matters to anyone who builds on these platforms, because each retirement is a migration for the teams that depend on it. {single} of the {len(by_parent)} names on the full list appear only once. The full ranking, including regulators and the market, is on <a href="/killed-by/">the killers page</a>.</p>

<h2 id="causes">Why AI products were shut down in {Y}</h2>
<p>The most common reason was replacement by a newer model: {len(by_dt.get("model-upgrade", []))} of {n} shutdowns. Vendors closing their own products or removing features account for another {len(by_dt.get("product-killed", [])) + len(by_dt.get("feature-removed", []))}. Company failures and acqui-hires add up to {len(by_dt.get("startup-failed", [])) + len(by_dt.get("acqui-hired", []))}.</p>
<figure>{dash_hbars(dt_bars)}<figcaption>Shutdowns in {Y} by kind of death. Count and share of {n}.</figcaption></figure>
<p>Each tombstone also records one specific cause. The eight most common in {Y}:</p>
{_tbl(["Cause of death", "Shutdowns"], cause_rows, (1,))}
<p>{absorbed} products or companies closed after a larger product, or the base models themselves, covered the same job. {len(replaced_by_ai)} products were closed with AI given as the replacement ({", ".join(link(o) for o in replaced_by_ai)}). {len(backlash)} features were pulled after public backlash, each within {max((life(o) for o in backlash), default=0)} days of launch.</p>

<h2 id="lifespan">How long AI products lived before shutting down</h2>
<p>The median AI product that died in {Y} lived {med(lives)}. {under1} of {n} ({pct(under1)}) lasted less than a year and {under2} ({pct(under2)}) less than two. The mean is longer, {format_lifespan_long(int(statistics.mean(lives)))}, because a few products that predate generative AI were retired this year.</p>
{_tbl(["Lifespan", "Shutdowns", "Share"], [(b, k, pct(k)) for b, k in bucket_rows], (1, 2))}
<p>The shortest lives of {Y} were {", ".join(f"{link(o)} ({format_lifespan_long(life(o))})" for o in shortest)}. The longest-lived entries were {", ".join(f"{link(o)} (launched {o['dateOpen'][:4]})" for o in oldest)}.{f" {len(revived)} of the {n} entries {'was' if len(revived) == 1 else 'were'} later reversed or softened ({', '.join(link(o) for o in revived)}). {'It stays' if len(revived) == 1 else 'They stay'} in the count, and {'its' if len(revived) == 1 else 'each'} tombstone says what happened next." if revived else ""}</p>

<h2 id="startups">AI startups that shut down in {Y}</h2>
<p>{len(startups)} startups in the {Y} data closed, went into liquidation, pivoted away from the product or were absorbed by a buyer that ended it. {len([o for o in startups if o.get("fundingM")])} of them disclosed funding. Across all {len(funded)} entries of {Y} with a disclosed figure, which adds {len(funded) - len([o for o in startups if o.get("fundingM")])} not filed as a startup, the total raised is {fmt_money_m(fund_total)}. Some of those companies still trade, so the figure is money raised and not money lost.</p>
{_tbl(["Startup", "Died", "Cause", "Lifespan", "Raised"], startup_rows, (4,), stack="line")}
<p>Set against the money going into AI, these sums are small. Crunchbase counted <a href="https://news.crunchbase.com/venture/q3-2026-global-startup-funding-ai-billion-dollar-rounds-exits-data/" rel="noopener">$102 billion of venture funding for AI companies in the third quarter of {Y}</a> alone. Funding figures for every dead AI startup on record are on the <a href="/funding/">failed AI startups page</a>.</p>

<h2 id="notice">How much notice vendors give before an AI shutdown</h2>
<p>The {len(nd)} announced shutdowns tracked on <a href="/coming-soon/">Dying soon</a> give a median of {med(nd)} between announcement and switch-off. {sum(1 for d in nd if d < 90)} give less than 90 days, and the shortest gives {nd[0]} days ({esc(notice[0][1]["name"])}).</p>
<p>The notice that vendors commit to in their published policies varies widely. As read in {MONTH_FULL[int(REPORT_POLICY_CHECKED[5:7]) - 1]} {REPORT_POLICY_CHECKED[:4]}:</p>
{_tbl(["Vendor", "Published notice before a model is retired", "Source"], policy_rows, stack="rows")}
<p>Anthropic's deprecation page lists dates for both the notice and the retirement, so its record can be measured: the eight Claude model IDs retired from the Claude API in {Y} had between 60 and 189 days of notice. A short published minimum is the figure to plan around, because a vendor can meet its policy and still leave a team 60 days to migrate. The <a href="/guides/model-deprecation-checklist/">model deprecation checklist</a> covers how to prepare.</p>

<h2 id="jobs">Job cuts attributed to AI in {Y}</h2>
<p>The <a href="/layoffs/">AI layoffs tracker</a> lists {len(lay)} layoff announcements dated {Y} in which the company gave AI as a reason, covering {lay_jobs:,} jobs. The largest were {", ".join(f"{esc(x['company'].split(' (')[0])} ({x['jobs']:,})" for x in lay_top)}.{f" {MONTH_FULL[int(lay_peak[0]) - 1]} had the most announcements, {lay_peak[1]}." if lay_peak else ""}</p>
<p>The tracker only includes named companies with a public source, so it undercounts. For scale, the outplacement firm Challenger, Gray &amp; Christmas reported that US employers cited AI for <a href="https://www.challengergray.com/blog/challenger-report-november-2026-job-cut-plans-rise-71/" rel="noopener">142,393 announced job cuts from January to November {Y}</a>.</p>

<h2 id="next">AI shutdowns already scheduled for {next_year}</h2>
<p>{len(due_next)} shutdowns already have a date in {next_year}{f", and {busiest_due[1]} of them fall in {MONTH_FULL[int(busiest_due[0][5:7]) - 1]}" if busiest_due else ""}. {", ".join(f"{esc(k)} ({v})" for k, v in due_vendor)} have the most on the calendar. The next five:</p>
{_tbl(["Shutting down", "Vendor", "Date"], [(esc(c["name"]), esc(c["killedBy"]), fmt_date(c["dateShutdown"])) for c in soonest], stack="line")}
<p>Every dated announcement is on <a href="/coming-soon/">Dying soon</a>, and <a href="/migrate/">What to migrate to</a> lists the replacement each vendor named. The dates are also available as a <a href="/deprecations.ics">calendar feed</a>.</p>

<h2 id="method">Method and data</h2>
<p>A shutdown is counted when an AI product, model, feature or company stopped working for its users on a date in {Y}, and a public source confirms it. Announcements are not counted until the date passes. Rumours, rebrands, price changes and "maintenance mode" with no end date are not counted. Hardware that still works after its maker stopped producing it is not counted. Products that predate generative AI are included when their owner retired them in favour of an AI product. Lifespan runs from public launch to the day the product stopped working. Each entry carries one cause of death and one killer, assigned by the editor from the sources, so those two fields involve judgment. The full rules are on the <a href="/about/">about page</a>.</p>
<p>The figures on this page are computed from the dataset each time the site is rebuilt, so a correction to an entry corrects the report. The {Y} entries are available as a <a href="/report/{Y}/ai-shutdowns-{Y}.csv" download>CSV file</a> ({n} rows), and the whole graveyard through the <a href="/api/">JSON API</a>.</p>
<p class="cite">To cite this report: Killed by AI, "{title}", {url}</p>
{signup("report-end")}
<p class="next">Related: <a href="/guides/why-ai-products-die/">Why AI products die</a> (all years) · <a href="/guides/model-deprecation-checklist/">How to survive an AI model deprecation</a> · <a href="/">The graveyard</a></p>
"""
    byline = (f'<p class="byline">By <a href="/about/">Patrik Rojan</a> · Published <time datetime="{REPORT_PUBLISHED}">{fmt_date(REPORT_PUBLISHED)}</time> · '
              f'Data to <time datetime="{last_death}">{fmt_date(last_death)}</time> · Computed from {n} tombstones</p>')
    ld = {"@context": "https://schema.org", "@graph": [
        {"@type": "BreadcrumbList", "itemListElement": [
            {"@type": "ListItem", "position": 1, "name": "Killed by AI", "item": SITE_URL},
            {"@type": "ListItem", "position": 2, "name": title, "item": url}]},
        {"@type": "Report", "@id": url + "#report", "headline": title, "name": title, "description": desc, "url": url, "mainEntityOfPage": url,
         "datePublished": REPORT_PUBLISHED, "dateModified": modified, "author": PERSON_REF,
         "publisher": {"@type": "Organization", "name": "Killed by AI", "url": SITE_URL},
         "image": SITE_URL + "og-image.png", "inLanguage": "en",
         "temporalCoverage": f"{Y}-01-01/{Y}-12-31", "isBasedOn": SITE_URL + "graveyard.json"},
        {"@type": "Dataset", "@id": url + "#data", "name": f"AI shutdowns {Y}", "description": f"{n} AI products, models and startups that shut down in {Y}, with launch date, death date, cause, killer and source.",
         "url": url, "creator": PERSON_REF, "temporalCoverage": f"{Y}-01-01/{Y}-12-31", "isAccessibleForFree": True,
         "distribution": [{"@type": "DataDownload", "encodingFormat": "text/csv", "contentUrl": f"{url}ai-shutdowns-{Y}.csv"}]}]}
    page = read_template("report-template.html")
    for k, v in {"{{TITLE}}": esc(f"{title}: {n} AI products and models that died | Killed by AI"), "{{META_DESC}}": esc(desc), "{{URL}}": url, "{{OG_TYPE}}": "article",
                 "{{NAV}}": site_nav(f"/report/{Y}/", f"/report/{Y}/"), "{{CRUMB}}": crumb_items(url, f"{Y} report"), "{{H1}}": esc(title),
                 "{{BYLINE}}": byline, "{{BODY}}": body, "{{FOOTER_LINKS}}": footer_links(),
                 "{{JSONLD}}": json.dumps(ld, indent=2, ensure_ascii=False)}.items():
        page = page.replace(k, v)
    d = ROOT / "report" / Y; d.mkdir(parents=True, exist_ok=True)
    (d / "index.html").write_text(page)
    (d / f"ai-shutdowns-{Y}.csv").write_text(_report_csv(rows))
    (ROOT / "report" / "index.html").write_text(REDIRECT_STUB.format(target=url))   # /report/ points at the latest edition
    print(f"Built report/{Y}/ from {n} tombstones")
    return url, modified


# ---------- /play/: which of two dead products lived longer, five pairs a game ----------
# Only products most readers have heard of, and only ones with a known launch date. The name and hint are what the player
# sees; the hint says what the product was and gives no dates. The lifespan comes from graveyard.json at build time.
PLAY_GRAVES = {
    "microsoft-clippy": ("Clippy", "The Microsoft Office paperclip"),
    "microsoft-tay": ("Microsoft Tay", "The Twitter bot that trolls corrupted"),
    "facebook-ai-chatbots-bob-alice": ("Bob & Alice", "Facebook bots that made up a shorthand"),
    "argo-ai": ("Argo AI", "Self-driving cars for Ford and VW"),
    "meta-galactica": ("Meta Galactica", "Wrote fake scientific papers"),
    "google-duplex-on-the-web": ("Duplex on the Web", "Google AI that filled in websites for you"),
    "openai-codex-api": ("OpenAI Codex API", "The model behind early GitHub Copilot"),
    "midjourney-free-tier": ("Midjourney's free trial", "25 free images per person"),
    "meta-blenderbot-3": ("BlenderBot 3", "The Meta chatbot that insulted Zuckerberg"),
    "openai-ai-text-classifier": ("OpenAI's AI detector", "Caught 26% of AI-written text"),
    "bing-chat": ("Bing Chat", "Microsoft's GPT-4 search chatbot"),
    "google-ai-test-kitchen": ("AI Test Kitchen", "Google's app for trying unreleased models"),
    "microsoft-cortana": ("Cortana", "Microsoft's answer to Siri"),
    "gpt-3-original-models": ("GPT-3", "OpenAI's davinci, curie, babbage and ada"),
    "google-bard": ("Google Bard", "Google's first answer to ChatGPT"),
    "chatgpt-plugins": ("ChatGPT Plugins", "Connected ChatGPT to Expedia and Zapier"),
    "mcdonald-s-ai-drive-thru-ibm": ("McDonald's AI drive-thru", "IBM's voice ordering system"),
    "claude-1": ("Claude 1", "Anthropic's first public model"),
    "moxie-robot": ("Moxie", "An $800 robot friend for children"),
    "google-jamboard": ("Google Jamboard", "A $5,000 digital whiteboard"),
    "dall-e-2": ("DALL·E 2", "OpenAI's second image model"),
    "humane-ai-pin": ("Humane AI Pin", "A $699 wearable with no screen"),
    "woebot": ("Woebot", "A therapy chatbot"),
    "gpt-4-5-preview": ("GPT-4.5", "OpenAI's model codenamed Orion"),
    "claude-3-5-sonnet": ("Claude 3.5 Sonnet", "Anthropic's coding favorite"),
    "dot-new-computer": ("Dot", "An AI companion app for iOS"),
    "limitless-pendant-rewind-ai": ("Limitless Pendant", "A $99 wearable that recorded conversations"),
    "gmailify": ("Gmailify", "Gmail features for Yahoo and Outlook mail"),
    "nyc-mycity-chatbot": ("NYC's MyCity chatbot", "Gave business owners illegal advice"),
    "gpt-4o-chatgpt": ("GPT-4o in ChatGPT", "The model users begged OpenAI to keep"),
    "google-interview-warmup": ("Interview Warmup", "Google's job interview practice tool"),
    "openai-sora": ("OpenAI Sora", "The text-to-video app"),
    "google-doppl": ("Google Doppl", "A virtual try-on app for clothes"),
    "google-whisk": ("Google Whisk", "Mixed several images into a new one"),
    "tv-time": ("TV Time", "An app for tracking the shows you watch"),
    "openai-operator-cua-preview": ("OpenAI Operator's model", "Clicked and typed its way around websites"),
    "github-models": ("GitHub Models", "A free playground for AI models"),
    "openai-atlas": ("OpenAI Atlas", "The ChatGPT web browser"),
    "openai-assistants-api": ("Assistants API", "OpenAI's first tool for building agents"),
    "google-assistant-on-mobile": ("Google Assistant", "The voice assistant on Android phones"),
    "notion-mail": ("Notion Mail", "Notion's AI email client"),
    "excel-copilot-function": ("Excel's =COPILOT()", "An AI model inside a spreadsheet cell"),
    "google-mixboard": ("Google Mixboard", "An AI mood board"),
    "amazon-mechanical-turk": ("Mechanical Turk", "Amazon's marketplace for small human tasks"),
    "openai-gpt-3-5-turbo": ("GPT-3.5 Turbo", "The engine of the original ChatGPT"),
    "gpt-4-original": ("GPT-4", "OpenAI's flagship after GPT-3.5"),
    "google-opal": ("Google Opal", "A no-code builder for AI mini-apps"),
    "chatgpt-custom-gpts": ("Custom GPTs", "ChatGPT versions anyone could build"),
    "mozilla-solo": ("Mozilla Solo", "An AI website builder for sole traders"),
}


def build_play(data):
    """Write /play/. The page is a game with little to read, so it is noindexed and left out of the sitemap."""
    by_slug = {i.get("slug") or slugify(i["name"]): i for i in data}
    graves = []
    for slug, (name, hint) in PLAY_GRAVES.items():
        i = by_slug.get(slug)
        if not i or is_revived(i):   # never fail the deploy over the game: drop the product and say so
            print(f"⚠ play/: {slug} is no longer in the graveyard; remove it from PLAY_GRAVES")
            continue
        days = days_between(i["dateOpen"], i["dateClose"])
        graves.append({"s": slug, "n": name, "h": hint, "d": days, "l": format_lifespan_long(days),
                       "y": "–".join(sorted({i["dateOpen"][:4], i["dateClose"][:4]}))})
    url = SITE_URL + "play/"
    # No ad script here: Google wants ads kept well away from game controls, and automatic ads cannot promise that.
    page = re.sub(r'<script async src="https://pagead2[^>]*></script>', "", read_template("play-template.html"))
    for k, v in {"{{URL}}": url, "{{NAV}}": site_nav("/play/", "/play/"), "{{COUNT}}": str(len(data)), "{{FOOTER_LINKS}}": footer_links(),
                 "{{PLAY_JSON}}": json.dumps(graves, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")}.items():
        page = page.replace(k, v)
    (ROOT / "play").mkdir(exist_ok=True)
    (ROOT / "play" / "index.html").write_text(page)
    print(f"Built play/ with {len(graves)} products")


def main():
    data = json.loads((ROOT / "graveyard.json").read_text())
    data.sort(key=lambda i: (i["dateClose"], i.get("dateAdded", "")), reverse=True)
    check_data(data)
    template = read_template("template.html")

    from collections import Counter as _Counter
    killer_counts = _Counter(i["killedBy"] for i in data)
    cards_html = "\n".join(render_card(item, killer_counts) for item in data)
    content_updated = max(lm(["graveyard.json"]), lm(["layoffs.json"]), lm(["coming-soon.json"]))
    jsonld = json.dumps(build_jsonld(data), indent=2)
    timeline_html, min_year, max_year, max_count = build_timeline(data)
    stats = build_stats(data)
    faq_schema, faq_html = build_faq(data)
    leaderboard_html = build_killer_leaderboard(data)
    pace_year, kills_ytd, pace_per_month, projected_eoy = build_pace(data)

    type_counts = {}
    for item in data:
        type_counts[item["type"]] = type_counts.get(item["type"], 0) + 1

    latest = max(data, key=lambda i: (i["dateClose"], i.get("dateAdded", "")))
    output = (template
              .replace("{{CARDS}}", cards_html)
              .replace("{{JSONLD}}", jsonld)
              .replace("{{FAQ_JSONLD}}", json.dumps(faq_schema, indent=2))
              .replace("{{FAQ_HTML}}", faq_html)
              .replace("{{COUNT}}", str(len(data)))
              .replace("{{TIMELINE}}", timeline_html)
              .replace("{{YEAR_RANGE}}", f"{min_year}-{max_year}")
              .replace("{{MAX_COUNT}}", str(max_count))
              .replace("{{AVG_LIFESPAN}}", stats["avg_lifespan"])
              .replace("{{TOP_KILLER}}", esc(stats["top_killer"]))
              .replace("{{TOP_KILLER_COUNT}}", str(stats["top_killer_count"]))
              .replace("{{SHORTEST_NAME}}", esc(stats["shortest_name"]))
              .replace("{{SHORTEST_DAYS}}", stats["shortest_days"])
              .replace("{{COUNT_APP}}", str(type_counts.get("app", 0)))
              .replace("{{COUNT_MODEL}}", str(type_counts.get("model", 0)))
              .replace("{{COUNT_SERVICE}}", str(type_counts.get("service", 0)))
              .replace("{{COUNT_STARTUP}}", str(type_counts.get("startup", 0)))
              .replace("{{COUNT_HARDWARE}}", str(type_counts.get("hardware", 0)))
              .replace("{{LEADERBOARD}}", leaderboard_html)
              .replace("{{YEAR_FACT}}", f"<b>{kills_ytd}</b> " + (f"died in {pace_year}" if projected_eoy is None else f"so far in {pace_year}"))
              .replace("{{PACE_TITLE}}", f"{pace_year} in numbers" if projected_eoy is None else f"{pace_year} so far")
              .replace("{{PACE_PER_MONTH}}", str(pace_per_month))
              .replace("{{PACE_TOTAL}}", f"<dt>Deaths in {pace_year}</dt><dd>{kills_ytd}</dd>" if projected_eoy is None else f"<dt>Projected by year end</dt><dd>~{projected_eoy}</dd>")
              .replace("{{FUNDING_B}}", f"{sum(d.get('fundingM', 0) for d in data) / 1000:.1f}")
              .replace("{{FOOTER_LINKS}}", footer_links())
              .replace("{{NAV}}", site_nav("/", "/"))
              .replace("{{LATEST_URL}}", "/dead/" + (latest.get("slug") or slugify(latest["name"])) + "/")
              .replace("{{LATEST_NAME}}", esc(latest["name"]))
              .replace("{{LATEST_DATE}}", datetime.strptime(latest["dateClose"], "%Y-%m-%d").strftime("%b %-d"))
              .replace("{{LAST_UPDATED}}", fmt_date(content_updated)))

    # Inject layoffs stats into main page
    layoffs_path_check = ROOT / "layoffs.json"
    if layoffs_path_check.exists():
        ldata = json.loads(layoffs_path_check.read_text())
        total_jobs_lost = sum(l["jobs"] for l in ldata)
        output = (output
                  .replace("{{TOTAL_JOBS_LOST}}", f"{total_jobs_lost:,}")
                  .replace("{{TOTAL_COMPANIES_LAYOFFS}}", str(len({company_key(l["company"]) for l in ldata}))))
    else:
        output = output.replace("{{TOTAL_JOBS_LOST}}", "0").replace("{{TOTAL_COMPANIES_LAYOFFS}}", "0")

    (ROOT / "index.html").write_text(output)

    # Per-product pages (/dead/<slug>/) and per-killer pages (/killed-by/<slug>/)
    ordered = sorted(data, key=lambda i: i["dateClose"])
    prod_tpl = read_template("product-template.html")
    for idx, item in enumerate(ordered):
        d = ROOT / "dead" / (item.get("slug") or slugify(item["name"])); d.mkdir(parents=True, exist_ok=True)
        (d / "index.html").write_text(render_product(item, ordered, idx, prod_tpl, len(data), killer_counts))
        for old in item.get("aliases", []):   # renamed entries keep their old URL as a redirect stub
            od = ROOT / "dead" / old; od.mkdir(parents=True, exist_ok=True)
            (od / "index.html").write_text(REDIRECT_STUB.format(target=product_url(item)))
    for old, path in RETIRED_REDIRECTS.items():
        od = ROOT / "dead" / old; od.mkdir(parents=True, exist_ok=True)
        (od / "index.html").write_text(REDIRECT_STUB.format(target=f"{SITE_URL}{path}"))
    list_tpl = read_template("list-template.html")
    render_index_pages(data, killer_counts, list_tpl)
    job_pages = render_jobs_pages(json.loads((ROOT / "layoffs.json").read_text()), list_tpl) if (ROOT / "layoffs.json").exists() else []
    if (ROOT / "layoffs.json").exists():
        render_job_risk(json.loads((ROOT / "layoffs.json").read_text()))
    # Role pages that no longer qualify (fewer than 2 layoffs) would otherwise linger with stale numbers.
    for d in (ROOT / "jobs").iterdir() if (ROOT / "jobs").exists() else []:
        if d.is_dir() and d.name not in job_pages:
            shutil.rmtree(d)
    import embed
    embed.build_embeds(ROOT, SITE_URL, data, json.loads((ROOT / "layoffs.json").read_text()) if (ROOT / "layoffs.json").exists() else [],
                       json.loads((ROOT / "coming-soon.json").read_text()) if (ROOT / "coming-soon.json").exists() else [],
                       publish, site_nav, footer_links, product_url,
                       lambda name: read_template(name).replace("{{FAQ_HTML}}", faq_section(EMBED_FAQ, "Embedding: frequently asked questions")).replace("{{FAQ_JSONLD}}", faq_jsonld(EMBED_FAQ)))
    killer_pages = []
    for killer, n in killer_counts.items():
        if n < 2:
            continue
        d = ROOT / "killed-by" / killer_slug(killer); d.mkdir(parents=True, exist_ok=True)
        (d / "index.html").write_text(render_killer_page(killer, [i for i in data if i["killedBy"] == killer], list_tpl, len(data)))
        killer_pages.append(killer)
    # A killer that drops below 2 tombstones loses its page; the old URL redirects instead of serving stale numbers.
    kept = {killer_slug(k) for k in killer_pages}
    for d in (ROOT / "killed-by").iterdir():
        if d.is_dir() and d.name not in kept:
            (d / "index.html").write_text(REDIRECT_STUB.format(target=f"{SITE_URL}killed-by/"))
    # Tombstones published too early (the product turned out not to be dead yet) keep their URL as a redirect
    # to the matching Dying-soon card instead of 404ing or still claiming a death.
    for slug, cs_name in RETIRED_TOMBSTONES.items():
        if any(i.get("slug") == slug for i in data):
            continue
        d = ROOT / "dead" / slug; d.mkdir(parents=True, exist_ok=True)
        (d / "index.html").write_text(REDIRECT_STUB.format(target=f"{SITE_URL}coming-soon/#{slugify(cs_name)}"))
    print(f"Built {len(ordered)} product pages and {len(killer_pages)} killer pages")
    (ROOT / "robots.txt").write_text(build_robots())
    # security.txt (RFC 9116): where to report a security problem. Expires is rolled forward by the daily build.
    wk = ROOT / ".well-known"; wk.mkdir(exist_ok=True)
    (wk / "security.txt").write_text(
        "Contact: https://www.linkedin.com/in/patrik-rojan/\n"
        f"Expires: {security_expiry()}\n"
        "Preferred-Languages: en\n"
        f"Canonical: {SITE_URL}.well-known/security.txt\n")
    (ROOT / "llms.txt").write_text(build_llms_txt())
    if ADSENSE_CLIENT:   # ads.txt tells ad buyers that Google is authorised to sell this site's ad space
        (ROOT / "ads.txt").write_text(f"google.com, {ADSENSE_CLIENT[3:]}, DIRECT, f08c47fec0942fa0\n")
    (ROOT / "feed.xml").write_text(build_rss(data))

    # Build Employee Graveyard
    layoffs_path = ROOT / "layoffs.json"
    if layoffs_path.exists():
        layoffs = json.loads(layoffs_path.read_text())
        layoffs_template = read_template("layoffs-template.html")
        roles_map = json.loads((ROOT / "roles.json").read_text())
        total_jobs = sum(l["jobs"] for l in layoffs)
        total_entries = len(layoffs)                                       # rows: "All 34 AI layoffs"
        total_companies = len({company_key(l["company"]) for l in layoffs})  # PayPal + PayPal (2026) = one company
        first_year = min(l["date"] for l in layoffs)[:4]
        layoffs_sorted = sorted(layoffs, key=lambda l: l["jobs"], reverse=True)
        now = datetime.utcnow()
        shown_year = stat_year([l["date"] for l in layoffs], STAT_MIN_LAYOFFS, now)
        in_progress = shown_year == now.year
        this_year = str(shown_year)

        by_role = {}
        for l in layoffs:
            for r in l.get("roleTags", []):
                by_role.setdefault(r, []).append(l)
        role_pages = {r for r, rows in by_role.items() if r != "various" and len(rows) >= 2}

        def role_chips(l):
            return " ".join(f'<span class="tag"><a href="/jobs/{r}/">{esc(roles_map.get(r, r))}</a></span>' if r in role_pages else f'<span class="tag">{esc(roles_map.get(r, r))}</span>'
                            for r in l.get("roleTags", []) if r != "various")

        def lrow(rank, l):
            fresh = (now - datetime.strptime(l["date"], "%Y-%m-%d")).days <= 45
            text = " ".join([l["company"], l["description"], l["roles"], " ".join(roles_map.get(r, r) for r in l.get("roleTags", []))]).lower()
            return f'''<article class="layoff-row" id="{slugify(l["company"])}" data-sort-row data-jobs="{l["jobs"]}" data-date="{l["date"].replace("-", "")}" data-name="{esc(l["company"].lower())}" data-f="{l["date"][:4]} {" ".join(l.get("roleTags", []))}" data-text="{esc(text)}">
  <div class="layoff-header">
    <h3 class="layoff-company"><span class="rank" title="Rank by jobs cut">#{rank}</span> {esc(l["company"])}{'<span class="badge-new">New</span>' if fresh else ""}</h3>
    <span class="layoff-count">{l["jobs"]:,}</span>
  </div>
  <p class="layoff-desc">{esc(l["description"])}</p>
  <p class="layoff-meta">
    <span class="tag layoff-date">{fmt_month(l["date"])}</span>
    {role_chips(l)}
    <span class="tag"><a class="layoff-source" href="{esc(l["source"])}" target="_blank" rel="noopener">Source ↗</a></span>
  </p>
</article>'''

        rows_html = "\n".join(lrow(k + 1, l) for k, l in enumerate(layoffs_sorted))

        by_year = {}
        by_year_n = {}
        by_year_c = {}
        for l in layoffs:
            y = l["date"][:4]
            by_year[y] = by_year.get(y, 0) + l["jobs"]
            by_year_n[y] = by_year_n.get(y, 0) + 1
            by_year_c.setdefault(y, set()).add(company_key(l["company"]))
        year_stats = " | ".join(f"{y}: {c:,}" for y, c in sorted(by_year.items()))
        year_table = ("<table class=\"year-table\"><thead><tr><th scope=\"col\">Year</th><th scope=\"col\">Layoffs</th><th scope=\"col\">Jobs cut, AI cited</th></tr></thead><tbody>"
                      + "".join(f"<tr><td>{y}</td><td>{by_year_n[y]}</td><td>{c:,}</td></tr>" for y, c in sorted(by_year.items()))
                      + f"<tr><th scope=\"row\">Total</th><th>{len(layoffs)}</th><th>{total_jobs:,}</th></tr></tbody></table>")
        largest = sorted([l for l in layoffs if l["date"].startswith(this_year)], key=lambda l: -l["jobs"])[:5]
        largest_html = "<ol class=\"largest\">" + "".join(f'<li><a href="#{slugify(l["company"])}"><b>{esc(l["company"])}</b>: {l["jobs"]:,} jobs</a> <span>{fmt_month(l["date"])}</span></li>' for l in largest) + "</ol>"
        this_year_jobs = by_year.get(this_year, 0)

        # --- dashboard ---
        jobs_sorted = sorted(l["jobs"] for l in layoffs)
        median_jobs = jobs_sorted[len(jobs_sorted) // 2] if len(jobs_sorted) % 2 else (jobs_sorted[len(jobs_sorted) // 2 - 1] + jobs_sorted[len(jobs_sorted) // 2]) // 2
        biggest = layoffs_sorted[0]
        role_rank = sorted(((r, sum(x["jobs"] for x in rows), len(rows)) for r, rows in by_role.items() if r != "various"), key=lambda t: -t[1])
        top_role = max(role_rank, key=lambda t: (t[2], t[1]))   # most often named; its job figure is the size of those layoffs
        latest = sorted(layoffs, key=lambda l: l["date"], reverse=True)
        prev_year = str(shown_year - 1)
        ytd_prev = sum(l["jobs"] for l in layoffs if l["date"][:4] == prev_year and (not in_progress or l["date"][5:] <= now.strftime("%m-%d")))
        tiles = "".join([
            dash_tile(f"{total_jobs:,}", "Jobs cut, AI blamed", f"across {total_companies} companies since {first_year}", hero=True),
            dash_tile(f"{this_year_jobs:,}", f"Cut in {this_year}", f"{len(by_year_c.get(this_year, ()))} companies · {prev_year}: {by_year.get(prev_year, 0):,}"),
            dash_tile(f"{biggest['jobs']:,}", "Biggest single cut", f"{esc(biggest['company'])}, {fmt_month(biggest['date'])}", href=f"#{slugify(biggest['company'])}"),
            dash_tile(f"{median_jobs:,}", "Median cut", "jobs per announcement"),
            dash_tile(esc(roles_map.get(top_role[0], top_role[0])), "Most-cited role", f"named in {top_role[2]} layoffs · {top_role[1]:,} jobs in those cuts", href=f"/jobs/{top_role[0]}/" if top_role[0] in role_pages else None, txt=True),
            dash_tile(esc(latest[0]["company"]), "Latest AI layoff", f"{latest[0]['jobs']:,} jobs · {fmt_month(latest[0]['date'])}", href=f"#{slugify(latest[0]['company'])}", txt=True),
        ])
        first_q = min(l["date"] for l in layoffs)
        qy, qq = int(first_q[:4]), (int(first_q[5:7]) - 1) // 3 + 1
        cur_q = (now.year, (now.month - 1) // 3 + 1)
        q_items = []
        while (qy, qq) <= cur_q:
            v = sum(l["jobs"] for l in layoffs if int(l["date"][:4]) == qy and (int(l["date"][5:7]) - 1) // 3 + 1 == qq)
            q_items.append((f"Q{qq} '{str(qy)[2:]}", v, fmt_k(v) if v else ""))
            qq += 1
            if qq == 5:
                qy, qq = qy + 1, 1
        now_q = f"Q{cur_q[1]} '{str(cur_q[0])[2:]}"
        now_note = f" {now_q} is in progress: {q_items[-1][1]:,} so far."
        if not q_items[-1][1]:   # a quarter with no layoffs yet gets no empty column
            q_items.pop(); now_note = ""
        peak_q = max(q_items, key=lambda t: t[1])
        cards = "".join([
            dash_card("AI layoffs by quarter", f"Jobs cut where the employer blamed AI. Peak: {peak_q[0]} with {peak_q[1]:,}.{now_note}", dash_vbars(q_items, now_q), wide=True),
            dash_card("Biggest AI layoffs", "Top 10 single announcements", dash_hbars([(l["company"], l["jobs"], fmt_k(l["jobs"]), f"#{slugify(l['company'])}") for l in layoffs_sorted[:10]])),
            dash_card("Layoffs that named each role", "Total size of the layoffs naming each role; a layoff that names several roles counts in full under each",
                      dash_hbars([(roles_map.get(r, r), j, fmt_k(j), f"/jobs/{r}/" if r in role_pages else None) for r, j, _ in role_rank[:10]])),
            dash_card("Latest AI layoffs", "Most recent announcements first",
                      '<ul class="recent">' + "".join(f'<li><a href="#{slugify(l["company"])}">{esc(l["company"])}</a> <em>{l["jobs"]:,}</em><span>{fmt_month(l["date"])}</span></li>' for l in latest[:8]) + "</ul>"),
            dash_card(f"{this_year} so far vs. {prev_year}" if in_progress else f"{this_year} vs. {prev_year}", f"Same calendar window, Jan 1 to {now.strftime('%b %-d')}" if in_progress else "Full calendar years, by date of announcement",
                      dash_hbars([(this_year, this_year_jobs, f"{this_year_jobs:,}", None), (prev_year, ytd_prev, f"{ytd_prev:,}", None)])
                      + f'<p class="dnote after">{"Up" if this_year_jobs >= ytd_prev else "Down"} {abs(this_year_jobs - ytd_prev) / max(ytd_prev, 1) * 100:.0f}% on {"the same point last year" if in_progress else prev_year}. Companies citing AI in {this_year}: {len(by_year_c.get(this_year, ()))}.</p>'),
        ])
        dashboard = f'<div class="dash"><div class="tiles">{tiles}</div><div class="dash-grid">{cards}</div></div>'
        years_desc = sorted(by_year_n, reverse=True)
        controls = dash_controls(f"All {total_entries} AI layoffs", "Search company, role or reason…",
                                 [("jobs:desc", "Biggest first"), ("date:desc", "Newest first"), ("date:asc", "Oldest first"), ("name:asc", "A-Z")],
                                 [("all", "All", total_entries)] + [(y, y, by_year_n[y]) for y in years_desc]
                                 + [(r, roles_map.get(r, r), n) for r, _, n in sorted(role_rank, key=lambda t: -t[2])[:4]])

        roles_by_mentions = sorted(role_rank, key=lambda t: (-t[2], -t[1]))[:3]
        role_name = lambda r: lc_label(roles_map.get(r, r))
        yr_jobs = sum(l["jobs"] for l in layoffs if l["date"][:4] == this_year)
        yr_n = sum(1 for l in layoffs if l["date"][:4] == this_year)
        top3 = layoffs_sorted[:3]
        layoffs_faq = [
            ("How many jobs have been lost to AI?",
             f"{total_jobs:,} jobs at {total_companies} companies since {first_year}, counting only layoffs where the company, its CEO or a regulatory filing "
             "named AI or automation as the reason. The real total is higher: most employers never say why they cut jobs, and those cuts are not counted here."),
            ("Which company has laid off the most people because of AI?",
             f"{esc(top3[0]['company'])}, with {top3[0]['jobs']:,} jobs cut in {fmt_month(top3[0]['date'])}. "
             f"{esc(top3[1]['company'])} follows with {top3[1]['jobs']:,} and {esc(top3[2]['company'])} with {top3[2]['jobs']:,}."),
            ("Which jobs is AI replacing first?",
             f"{role_name(roles_by_mentions[0][0]).capitalize()} is named most often: {roles_by_mentions[0][2]} of the {total_entries} layoffs here mention it. "
             f"{role_name(roles_by_mentions[1][0]).capitalize()} ({roles_by_mentions[1][2]} layoffs) and {role_name(roles_by_mentions[2][0])} ({roles_by_mentions[2][2]}) come next. "
             'Each role has its own page under <a href="/jobs/">jobs replaced by AI</a>.'),
            (f"How many AI layoffs have there been in {this_year}?",
             f"{yr_jobs:,} jobs across {yr_n} layoffs so far in {this_year}. At the same point in {prev_year} the count was {ytd_prev:,}.") if in_progress else
            (f"How many AI layoffs were there in {this_year}?",
             f"{yr_jobs:,} jobs across {yr_n} layoffs in {this_year}, against {ytd_prev:,} jobs in {prev_year}."
             + (f" {now.year} has {by_year[str(now.year)]:,} so far." if by_year.get(str(now.year)) else "")),
            ("What counts as an AI layoff on this tracker?",
             "Only a cut the employer itself tied to AI: a statement from the company or its CEO, an internal memo, or a regulatory filing. "
             "A layoff at an AI company, or one a reporter linked to AI without the company saying so, is left out."),
            ("Where do the numbers come from?",
             "Every row links its source: the company's own announcement, memo or SEC filing where one exists, otherwise reporting from outlets that name their sources. "
             "Where only a WARN filing is public, that smaller number is used and the entry says the real total is larger."),
        ]
        layoffs_out = (layoffs_template
                       .replace("{{FAQ_HTML}}", faq_section(layoffs_faq, "AI layoffs: frequently asked questions"))
                       .replace("{{FAQ_JSONLD}}", faq_jsonld(layoffs_faq))
                       .replace("{{JSONLD}}", json.dumps(build_layoffs_jsonld(ldata), indent=2))
                       .replace("{{BREADCRUMB}}", json.dumps(build_breadcrumb("AI Layoffs Tracker", "layoffs"), indent=2))
                       .replace("{{DASH_CSS}}", DASH_CSS)
                       .replace("{{DASH_JS}}", DASH_JS)
                       .replace("{{DASHBOARD}}", dashboard)
                       .replace("{{CONTROLS}}", controls)
                       .replace("{{ROWS}}", rows_html)
                       .replace("{{TOTAL_JOBS}}", f"{total_jobs:,}")
                       .replace("{{TOTAL_COMPANIES}}", str(total_companies))
                       .replace("{{BIGGEST}}", esc(f"{biggest['company']}'s {biggest['jobs']:,}"))
                       .replace("{{TOP_ROLE}}", esc(lc_label(roles_map.get(top_role[0], top_role[0]))))
                       .replace("{{FIRST_YEAR}}", first_year)
                       .replace("{{YEAR_STATS}}", year_stats)
                       .replace("{{YEAR_TABLE}}", year_table)
                       .replace("{{LARGEST_HTML}}", largest_html)
                       .replace("{{THIS_YEAR}}", this_year)
                       .replace("{{THIS_YEAR_JOBS}}", f"{this_year_jobs:,}")
                       .replace("{{FOOTER_LINKS}}", footer_links())
                       .replace("{{LAST_UPDATED}}", fmt_date(lm(["layoffs.json"]))))
        publish("layoffs", layoffs_out)
        print(f"Built layoffs.html with {total_companies} companies, {total_jobs:,} jobs")

    # Build Funding Burned page
    funded = sorted(
        [i for i in data if i.get("fundingM")],
        key=lambda i: i["fundingM"],
        reverse=True,
    )
    if funded:
        fund_template = read_template("funding-template.html")
        total_m = sum(i["fundingM"] for i in funded)
        total_b = f"{total_m / 1000:.1f}"

        def days_alive(i):
            return max((datetime.strptime(i["dateClose"], "%Y-%m-%d") - datetime.strptime(i["dateOpen"], "%Y-%m-%d")).days, 1)

        def burn_day(i):
            return i["fundingM"] * 1e6 / days_alive(i)

        def fmt_burn(v):
            return f"${v / 1e6:.1f}M" if v >= 1e6 else f"${v / 1e3:,.0f}K"

        def frow(rank, i):
            slug = i.get("slug") or slugify(i["name"])
            yrs = days_alive(i) / 365.25
            text = " ".join([i["name"], i["description"], i.get("killedBy", ""), i.get("causeOfDeath", "")]).lower()
            killer = i.get("killedBy", "")
            return f'''<article class="fund-row" id="{slug}" data-sort-row data-fund="{i["fundingM"]}" data-date="{i["dateClose"].replace("-", "")}" data-burn="{burn_day(i):.0f}" data-life="{days_alive(i)}" data-name="{esc(i["name"].lower())}" data-f="{i.get("deathType", "")} {i["dateClose"][:4]}" data-text="{esc(text)}">
  <div class="fund-header">
    <h3 class="fund-name"><span class="rank" title="Rank by money raised">#{rank}</span> <a href="/dead/{slug}/">{esc(i["name"])}</a></h3>
    <span class="fund-amount">{fmt_money_m(i["fundingM"])}</span>
  </div>
  <p class="fund-desc">{esc(i["description"])}</p>
  <p class="fund-meta">
    <span class="tag">{esc(DEATH_LABEL.get(i.get("deathType"), "Killed"))}</span>
    <span class="tag fund-dates">{i["dateOpen"][:4]} to {fmt_month(i["dateClose"])}</span>
    <span class="tag fund-dates">{yrs:.1f} yrs</span>
    <span class="tag fund-dates">{fmt_burn(burn_day(i))}/day</span>
    {f'<span class="tag fund-dates">Killed by {esc(killer)}</span>' if killer else ""}
    {f'<span class="tag"><a class="fund-source" href="{esc(i["link"])}" target="_blank" rel="noopener">Source ↗</a></span>' if i.get("link") else ""}
  </p>
</article>'''

        fund_rows = "\n".join(frow(k + 1, i) for k, i in enumerate(funded))

        # --- dashboard ---
        fm = sorted(i["fundingM"] for i in funded)
        median_m = fm[len(fm) // 2] if len(fm) % 2 else (fm[len(fm) // 2 - 1] + fm[len(fm) // 2]) / 2
        top = funded[0]
        fastest = max(funded, key=burn_day)
        avg_life = sum(days_alive(i) for i in funded) / len(funded) / 365.25
        this_year = str(stat_year([i["dateClose"] for i in funded], STAT_MIN_FUNDED))
        ytd = [i for i in funded if i["dateClose"][:4] == this_year]
        slug_of = lambda i: i.get("slug") or slugify(i["name"])
        tiles = "".join([
            dash_tile(f"${total_b}B", "Funding burned", f"raised by {len(funded)} dead AI companies", hero=True),
            dash_tile(fmt_money_m(sum(i["fundingM"] for i in ytd)), f"Died in {this_year}", f"{len(ytd)} companies" + (" so far" if this_year == str(datetime.utcnow().year) else "")),
            dash_tile(fmt_money_m(top["fundingM"]), "Most expensive death", esc(top["name"]), href=f"/dead/{slug_of(top)}/"),
            dash_tile(fmt_money_m(median_m), "Median raise", "for a failed AI startup"),
            dash_tile(fmt_burn(burn_day(fastest)) + "/day", "Fastest burn", esc(fastest["name"]), href=f"/dead/{slug_of(fastest)}/"),
            dash_tile(f"{avg_life:.1f} yrs", "Average lifespan", "founding to shutdown"),
        ])
        years = sorted({i["dateClose"][:4] for i in funded})
        y_items = [(y, sum(i["fundingM"] for i in funded if i["dateClose"][:4] == y), "") for y in years]
        y_items = [(y, v, fmt_money_m(v)) for y, v, _ in y_items]
        by_death = {}
        for i in funded:
            k = i.get("deathType", "startup-failed")
            m, n = by_death.get(k, (0, 0))
            by_death[k] = (m + i["fundingM"], n + 1)
        by_killer = {}
        for i in funded:
            k = i.get("killedBy") or "Unknown"
            by_killer[k] = by_killer.get(k, 0) + i["fundingM"]
        burners = sorted(funded, key=burn_day, reverse=True)[:10]
        cards = "".join([
            dash_card("Funding burned, by year of death", "Total raised by AI companies that died that year", dash_vbars(y_items, this_year), wide=True),
            dash_card("Most expensive AI failures", "Top 10 by total funding raised", dash_hbars([(i["name"], i["fundingM"], fmt_money_m(i["fundingM"]), f"/dead/{slug_of(i)}/") for i in funded[:10]])),
            dash_card("Fastest cash burn", "Funding raised ÷ days alive", dash_hbars([(i["name"], burn_day(i), fmt_burn(burn_day(i)) + "/d", f"/dead/{slug_of(i)}/") for i in burners])),
            dash_card("How they died", "Funding lost by cause of death",
                      dash_hbars([(f"{DEATH_LABEL.get(k, k)} ({n})", m, fmt_money_m(m), None) for k, (m, n) in sorted(by_death.items(), key=lambda kv: -kv[1][0])])),
            dash_card("Who killed the money", "Funding lost, by what killed it",
                      dash_hbars([(k, m, fmt_money_m(m), f"/killed-by/{killer_slug(k)}/" if killer_counts.get(k, 0) >= 2 else None) for k, m in sorted(by_killer.items(), key=lambda kv: -kv[1])[:8]])),
        ])
        dashboard = f'<div class="dash"><div class="tiles">{tiles}</div><div class="dash-grid">{cards}</div></div>'
        controls = dash_controls(f"All {len(funded)} failed AI companies", "Search company, cause or killer…",
                                 [("fund:desc", "Most raised"), ("date:desc", "Most recent death"), ("burn:desc", "Fastest burn"), ("life:desc", "Longest-lived"), ("life:asc", "Shortest-lived"), ("name:asc", "A-Z")],
                                 [("all", "All", len(funded))] + [(k, DEATH_LABEL.get(k, k), n) for k, (m, n) in sorted(by_death.items(), key=lambda kv: -kv[1][1])]
                                 + [(y, y, sum(1 for i in funded if i["dateClose"][:4] == y)) for y in sorted(years, reverse=True)[:3]])

        from collections import Counter as _Causes
        causes = _Causes(i.get("causeOfDeath", "") for i in funded if i.get("causeOfDeath")).most_common(3)
        funding_faq = [
            ("How much money have failed AI startups burned?",
             f"${total_b} billion, raised by {len(funded)} AI companies that shut down, were acqui-hired or ran out of money. "
             "The figure is the total funding each company is reported to have raised before it died."),
            ("What is the most expensive AI startup failure?",
             f'<a href="/dead/{slug_of(funded[0])}/">{esc(funded[0]["name"])}</a>, which raised {fmt_money_m(funded[0]["fundingM"])} and died in {fmt_month(funded[0]["dateClose"])}. '
             f'{esc(funded[1]["name"])} ({fmt_money_m(funded[1]["fundingM"])}) and {esc(funded[2]["name"])} ({fmt_money_m(funded[2]["fundingM"])}) follow.'),
            ("Which failed AI startup burned money fastest?",
             f'{esc(fastest["name"])}: {fmt_money_m(fastest["fundingM"])} over {days_alive(fastest) / 365.25:.1f} years, about {fmt_burn(burn_day(fastest))} a day.'),
            ("How long does a failed AI startup last?",
             f"{avg_life:.1f} years on average from founding to shutdown, across the {len(funded)} companies on this list. The median company raised {fmt_money_m(median_m)}."),
            ("Why do AI startups fail?",
             "The most common causes of death on this list are " + ", ".join(f"{lc_label(c)} ({n})" for c, n in causes[:-1]) + f" and {lc_label(causes[-1][0])} ({causes[-1][1]}). "
             "Each entry names its own cause and what killed it."),
            ("Does an acqui-hire count as a failure?",
             "Yes, when the buyer hired the team and the product was shut down. Investors are sometimes repaid in those deals, "
             "so the figure shown is what the company raised, not a measured loss."),
        ]
        fund_out = (fund_template
                    .replace("{{FAQ_HTML}}", faq_section(funding_faq, "Failed AI startups: frequently asked questions"))
                    .replace("{{FAQ_JSONLD}}", faq_jsonld(funding_faq))
                    .replace("{{JSONLD}}", json.dumps({"@context": "https://schema.org", "@graph": [
                        {k: v for k, v in build_funding_jsonld(funded, total_b).items() if k != "@context"},
                        webpage_node(SITE_URL + "funding/", "Failed AI Startups and the Funding They Burned",
                                     f"{len(funded)} AI companies that shut down, were acqui-hired or ran out of money after raising ${total_b} billion.",
                                     lm(["graveyard.json", "funding-template.html"]), {"@type": "CollectionPage"})]}, indent=2))
                    .replace("{{BREADCRUMB}}", json.dumps(build_breadcrumb("Funding Burned", "funding"), indent=2))
                    .replace("{{DASH_CSS}}", DASH_CSS)
                    .replace("{{DASH_JS}}", DASH_JS)
                    .replace("{{DASHBOARD}}", dashboard)
                    .replace("{{CONTROLS}}", controls)
                    .replace("{{ROWS}}", fund_rows)
                    .replace("{{FOOTER_LINKS}}", footer_links())
                    .replace("{{TOTAL_B}}", total_b)
                    .replace("{{COUNT}}", str(len(funded)))
                    .replace("{{TOP1}}", esc(f"{top['name']}'s {fmt_money_m(top['fundingM'])}"))
                    .replace("{{TOP2}}", esc(f"{funded[1]['name']}'s {fmt_money_m(funded[1]['fundingM'])}"))
                    .replace("{{LAST_UPDATED}}", fmt_date(lm(["graveyard.json"]))))
        publish("funding", fund_out)
        print(f"Built funding.html: ${total_b}B across {len(funded)} startups")

    # Build Coming Soon page
    cs_path = ROOT / "coming-soon.json"
    if cs_path.exists():
        cs_data = json.loads(cs_path.read_text())
        cs_template = read_template("coming-soon-template.html")
        cs_sorted = sorted(cs_data, key=lambda i: i["dateShutdown"])
        now = datetime.utcnow()
        gy_names = {(g.get("slug") or slugify(g["name"])): g["name"] for g in data}
        upcoming = [i for i in cs_sorted if i["dateShutdown"] >= now.strftime("%Y-%m-%d")] or cs_sorted
        if upcoming:
            y0, y1 = upcoming[0]["dateShutdown"][:4], upcoming[-1]["dateShutdown"][:4]
            cs_span = y0 if y0 == y1 else f"{y0}-{y1[2:]}"
            first_m, last_m = fmt_month(upcoming[0]["dateShutdown"]), fmt_month(upcoming[-1]["dateShutdown"])
            cs_range = first_m if first_m == last_m else f"{first_m} to {last_m}"
        else:
            cs_span, cs_range = str(now.year), "none scheduled"

        cs_rows = []
        for item in cs_sorted:
            shutdown = datetime.strptime(item["dateShutdown"], "%Y-%m-%d")
            days_left = (shutdown.date() - now.date()).days
            # the figure is bold and in the page accent; the page script recomputes it on every visit
            if days_left > 0:
                countdown = f"<b>{days_left}</b> day{'' if days_left == 1 else 's'} left"
                dead_class = ""
            elif days_left == 0:
                countdown = "<b>Today</b>"
                dead_class = ""
            else:
                countdown = "<b>Dead</b>"
                dead_class = " dead"
            overdue = days_left < 0 and still_alive(item)
            if overdue:   # the announced date passed but the thing still runs: say so instead of calling it dead
                countdown, dead_class = "<b>Overdue</b>", " overdue"

            tomb = ""
            if item.get("graveyardSlug") in gy_names:   # a related tombstone (e.g. the app died, this channel still lives)
                tomb = f'<a class="doom-tomb" href="/dead/{esc(item["graveyardSlug"])}/">Related: the {esc(gy_names[item["graveyardSlug"]])} tombstone →</a>'
            cs_rows.append(
                f'''<article class="doom-card" id="{slugify(item["name"])}">
  <h2 class="doom-name">{esc(item["name"])}</h2>
  <div class="doom-when">
    <p class="doom-countdown{dead_class}"{"" if overdue else f' data-shutdown="{item["dateShutdown"]}"'}>{countdown}</p>
    <p class="doom-date">{"Was due" if overdue else "Shutdown"}: <time datetime="{item["dateShutdown"]}">{fmt_date(item["dateShutdown"])}</time></p>
    {f'<p class="doom-alive">Still running on <time datetime="{item["aliveAsOf"]}">{fmt_date(item["aliveAsOf"])}</time></p>' if overdue else ""}
  </div>
  <p class="doom-desc">{esc(item["description"])}</p>
  <p class="doom-meta"><span>Killed by: {esc(item["killedBy"])}</span> <span>Replacement: {esc(item["replacement"])}</span></p>
  <p class="doom-links"><a class="doom-source" href="{esc(item["link"])}" target="_blank" rel="noopener">Source</a>{tomb}</p>
</article>'''
            )

        nxt = upcoming[:3]
        day = lambda i: datetime.strptime(i["dateShutdown"], "%Y-%m-%d").strftime("%B %-d")
        cs_faq = [
            ("Which AI models are being shut down next?",
             (f"{esc(nxt[0]['name'])} on {day(nxt[0])}, then {esc(nxt[1]['name'])} on {day(nxt[1])} and {esc(nxt[2]['name'])} on {day(nxt[2])}. " if len(nxt) == 3 else "")
             + f"The schedule above covers {len(cs_sorted)} products, {cs_range}."),
            ("How do I get notified before an AI model is retired?",
             'Subscribe to the <a href="#calendar">shutdown calendar</a> at the top of this page in Apple Calendar, Outlook or Google Calendar. '
             "Each shutdown appears as a calendar event, and the feed updates as dates are added or moved."),
            ("What happens when an AI model is deprecated?",
             "The vendor announces a retirement date and usually names a replacement. After that date, requests to the old model ID fail or are routed to a newer model, "
             "so anything pinned to the old ID has to be updated first."),
            ("Where do these shutdown dates come from?",
             "From the vendor's own deprecation page, changelog or announcement, linked as the source on each entry. "
             "A date that passes while the product is still running is marked Overdue until the shutdown is confirmed."),
            ("What happens to a product after its shutdown date?",
             'Once the shutdown is confirmed it moves to <a href="/">the AI graveyard</a> with its launch date, cause of death and source.'),
        ]
        cs_out = (cs_template
                  .replace("{{FAQ_HTML}}", faq_section(cs_faq, "AI shutdowns: frequently asked questions"))
                  .replace("{{FAQ_JSONLD}}", faq_jsonld(cs_faq))
                  .replace("{{JSONLD}}", json.dumps(build_coming_soon_jsonld(cs_data), indent=2))
                  .replace("{{BREADCRUMB}}", json.dumps(build_breadcrumb("Coming Soon", "coming-soon"), indent=2))
                  .replace("{{ROWS}}", "\n".join(cs_rows))
                  .replace("{{FOOTER_LINKS}}", footer_links())
                  .replace("{{LAST_UPDATED}}", fmt_date(lm(["coming-soon.json"])))
                  .replace("{{YEAR_SPAN}}", cs_span)
                  .replace("{{SHUTDOWN_RANGE}}", esc(cs_range))
                  .replace("{{COUNT}}", str(len(cs_sorted))))
        publish("coming-soon", cs_out)
        # RFC 5545 requires CRLF line endings; also fold lines at 75 octets so strict clients (Google Calendar) accept it
        ics_lines = []
        for line in build_ics(cs_data).replace("\r\n", "\n").split("\n"):
            enc = line.encode("utf-8")
            while len(enc) > 73:
                cut = 73
                while cut > 0 and (enc[cut] & 0xC0) == 0x80:  # don't split a UTF-8 sequence
                    cut -= 1
                ics_lines.append(enc[:cut].decode("utf-8")); enc = b" " + enc[cut:]
            ics_lines.append(enc.decode("utf-8"))
        (ROOT / "deprecations.ics").write_bytes("\r\n".join(ics_lines).encode("utf-8"))
        print(f"Built coming-soon.html with {len(cs_sorted)} entries")

    # Build the newsletter page: the signup form plus this week's summary, which is also what the weekly email will carry
    if NEWSLETTER_ENDPOINT:
        nl_url = SITE_URL + "newsletter/"
        label, issue_html, counts = build_issue(data, json.loads((ROOT / "layoffs.json").read_text()), json.loads((ROOT / "coming-soon.json").read_text()))
        nl_title = "Killed by AI Weekly: AI Shutdowns and Layoffs by Email"
        nl_desc = "A free weekly email: the AI products that died, the layoffs where the company named AI, and the shutdowns due next. Each item dated and sourced."
        nl_ld = {"@context": "https://schema.org", "@graph": [
            {"@type": "BreadcrumbList", "itemListElement": [
                {"@type": "ListItem", "position": 1, "name": "Killed by AI", "item": SITE_URL},
                {"@type": "ListItem", "position": 2, "name": "Weekly newsletter", "item": nl_url}]},
            webpage_node(nl_url, nl_title, nl_desc, datetime.utcnow().strftime("%Y-%m-%d"))]}
        nl_out = read_template("newsletter-template.html")
        for k, v in {"{{TITLE}}": esc(nl_title), "{{META_DESC}}": esc(nl_desc), "{{URL}}": nl_url, "{{NAV}}": site_nav(None),
                     "{{CRUMB}}": crumb_items(nl_url, "Weekly newsletter"), "{{FORM}}": newsletter_form("page"),
                     "{{LEAVE_FORM}}": newsletter_form("leave", "unsubscribe"), "{{WEEK_LABEL}}": label, "{{ISSUE}}": issue_html,
                     "{{FOOTER_LINKS}}": footer_links("/newsletter/"), "{{JSONLD}}": json.dumps(nl_ld, indent=2, ensure_ascii=False)}.items():
            nl_out = nl_out.replace(k, v)
        (ROOT / "newsletter").mkdir(exist_ok=True)
        (ROOT / "newsletter" / "index.html").write_text(nl_out)
        print(f"Built newsletter/ with {counts[0]} deaths, {counts[1]} layoffs, {counts[2]} upcoming shutdowns this week")

    # Build /privacy/
    pv_url = SITE_URL + "privacy/"
    pv_title = "Privacy Policy | Killed by AI"
    pv_desc = "What killedbyai.net collects and why: the newsletter list, analytics and advertising cookies, what stays on your device, who hosts it, and your rights."
    li = '<a href="https://www.linkedin.com/in/patrik-rojan/" target="_blank" rel="noopener">LinkedIn</a>'
    mail = f'<a href="mailto:{PRIVACY_EMAIL}">{PRIVACY_EMAIL}</a>' if PRIVACY_EMAIL else ""
    contact = (f"For anything about your data, write to {mail}." if mail else f"For anything about your data, message him on {li}.")
    contact_short = (f"To use any of these rights, write to {mail}." if mail else f"To use any of these rights, message Patrik Rojan on {li}.")
    pv_ld = {"@context": "https://schema.org", "@graph": [
        {"@type": "BreadcrumbList", "itemListElement": [
            {"@type": "ListItem", "position": 1, "name": "Killed by AI", "item": SITE_URL},
            {"@type": "ListItem", "position": 2, "name": "Privacy policy", "item": pv_url}]},
        webpage_node(pv_url, pv_title, pv_desc, PRIVACY_UPDATED)]}
    pv_out = read_template("privacy-template.html")
    for k, v in {"{{TITLE}}": esc(pv_title), "{{META_DESC}}": esc(pv_desc), "{{URL}}": pv_url, "{{NAV}}": site_nav(None),
                 "{{CRUMB}}": crumb_items(pv_url, "Privacy policy"), "{{UPDATED}}": fmt_date(PRIVACY_UPDATED), "{{CONTACT}}": contact,
                 "{{CONTACT_SHORT}}": contact_short, "{{FOOTER_LINKS}}": footer_links(), "{{JSONLD}}": json.dumps(pv_ld, indent=2, ensure_ascii=False)}.items():
        pv_out = pv_out.replace(k, v)
    (ROOT / "privacy").mkdir(exist_ok=True)
    (ROOT / "privacy" / "index.html").write_text(pv_out)

    # Build /migrate/: every scheduled shutdown with its deadline and the vendor's named replacement, plus dead products
    # whose vendor said what comes next. Sponsored alternatives come from migrate.json and are always labelled.
    mg_cs = sorted(json.loads((ROOT / "coming-soon.json").read_text()), key=lambda c: c["dateShutdown"])
    mg_now = datetime.utcnow()
    mg_today = mg_now.strftime("%Y-%m-%d")
    placements = json.loads((ROOT / "migrate.json").read_text()).get("placements", []) if (ROOT / "migrate.json").exists() else []
    vendor_group = lambda k: {"Google Cloud": "Google", "Microsoft Azure": "Microsoft", "GitHub / Microsoft": "Microsoft", "GitHub": "Microsoft"}.get(k, k)
    from collections import Counter as _V
    mg_gone = sorted([i for i in data if i.get("replacement")], key=lambda i: i["dateClose"], reverse=True)
    v_counts = _V(vendor_group(c["killedBy"]) for c in mg_cs) + _V(vendor_group(i["killedBy"]) for i in mg_gone)
    v_main = [v for v, n in v_counts.most_common() if n >= 2]
    v_of = lambda k: vendor_group(k) if vendor_group(k) in v_main else "Other"

    def sponsor_html(name, killer):
        out = []
        for pl in placements:
            hit = any(w in name.lower() for w in pl.get("match", [])) or (pl.get("vendor") and vendor_group(pl["vendor"]) == vendor_group(killer))
            if hit:
                out.append(f'<p class="sponsor"><span class="tag">Sponsored</span><a href="{esc(pl["url"])}" target="_blank" rel="sponsored noopener">{esc(pl["name"])}</a>: {esc(pl["blurb"])}</p>')
        return "".join(out)

    def mg_row(name, killer, when_html, to_text, src, src_label, anchor):
        ext = ' target="_blank" rel="noopener"'
        return (f'<li class="mg" id="{anchor}" data-vendor="{esc(v_of(killer))}"><div><span class="mg-k">Leaving</span><h3>{esc(name)}</h3>'
                f'<p class="mg-meta">{when_html} · Killed by {esc(killer)}</p></div>'
                f'<div><span class="mg-k">Move to</span><p class="mg-to">{esc(to_text)}</p>'
                + (f'<a class="mg-src" href="{esc(src)}"{ext if src.startswith("http") else ""}>{src_label}</a>' if src else "")
                + f'</div>{sponsor_html(name, killer)}</li>')

    rows_soon = []
    for c in mg_cs:
        left = (datetime.strptime(c["dateShutdown"], "%Y-%m-%d").date() - mg_now.date()).days
        state = f"<b>{left} day{'' if left == 1 else 's'} left</b>" if left > 0 else "<b>Today</b>" if left == 0 else "Date passed"
        rows_soon.append(mg_row(c["name"], c["killedBy"], f'{state} · {fmt_date(c["dateShutdown"])}', c.get("replacement") or "No replacement named.",
                                c.get("link", ""), "Source ↗", slugify(c["name"])))
    rows_gone = [mg_row(i["name"], i["killedBy"], f'Shut down {fmt_date(i["dateClose"])}', i["replacement"], product_url(i), "Full story", (i.get("slug") or slugify(i["name"])))
                 for i in mg_gone]
    tabs_html = (f'<button type="button" class="tab" data-vendor="all" aria-pressed="true">All ({len(mg_cs) + len(mg_gone)})</button>'
                 + "".join(f'<button type="button" class="tab" data-vendor="{esc(v)}" aria-pressed="false">{esc(v)} ({v_counts[v]})</button>' for v in v_main)
                 + (f'<button type="button" class="tab" data-vendor="Other" aria-pressed="false">Other ({sum(n for v, n in v_counts.items() if v not in v_main)})</button>' if len(v_counts) > len(v_main) else ""))
    mg_url = SITE_URL + "migrate/"
    mg_title = "AI Model Shutdowns: What to Migrate To, With Deadlines"
    mg_desc = f"{len(mg_cs)} AI models and tools with a shutdown date, each with its deadline and the replacement the vendor names. OpenAI, Google, Azure, AWS and more."
    mg_faq = [
        ("What should I migrate to when an AI model is deprecated?",
         "Start with the replacement the vendor names, shown next to each entry on this page, and test it against your own prompts before the deadline. "
         "A newer model can answer differently even when the vendor presents it as the direct successor."),
        ("What happens if I miss the shutdown date?",
         "It depends on the vendor. Some return an error for the retired model ID. Others reroute requests to a newer model without failing, "
         "which changes your output and can change what you are billed. The shutdown calendar notes it when a vendor has announced rerouting."),
        ("Where do the replacements on this page come from?",
         "From the source linked on each row: the vendor's own deprecation page, changelog or announcement where one exists, otherwise named reporting. Where the vendor names no replacement, the row says so."),
        ("Are the alternatives on this page paid placements?",
         "The replacement on each row is the vendor's own recommendation and is never paid for. A sponsored alternative is shown on a separate line and labelled Sponsored. "
         + ("None are running at the moment." if not placements else f"{len(placements)} {'is' if len(placements) == 1 else 'are'} running at the moment.")),
    ]
    mg_ld = {"@context": "https://schema.org", "@graph": [
        {"@type": "BreadcrumbList", "itemListElement": [
            {"@type": "ListItem", "position": 1, "name": "Killed by AI", "item": SITE_URL},
            {"@type": "ListItem", "position": 2, "name": "Migration guide", "item": mg_url}]},
        webpage_node(mg_url, mg_title, mg_desc, lm(["coming-soon.json", "graveyard.json", "migrate.json"]), {"@type": "CollectionPage"}),
        {"@type": "ItemList", "name": "AI shutdowns and their replacements", "numberOfItems": len(mg_cs),
         "itemListElement": [{"@type": "ListItem", "position": k + 1, "name": c["name"], "url": f"{mg_url}#{slugify(c['name'])}"} for k, c in enumerate(mg_cs)]}]}
    mg_out = read_template("migrate-template.html")
    for k, v in {"{{TITLE}}": esc(mg_title), "{{META_DESC}}": esc(mg_desc), "{{URL}}": mg_url, "{{NAV}}": site_nav("/coming-soon/"),
                 "{{CRUMB}}": crumb_items(mg_url, "Migration guide"), "{{COUNT_SOON}}": str(len(mg_cs)), "{{TABS}}": tabs_html,
                 "{{UPDATED}}": fmt_date(lm(["coming-soon.json"])), "{{ROWS_SOON}}": "\n".join(rows_soon), "{{ROWS_GONE}}": "\n".join(rows_gone),
                 "{{SPONSOR_NOTE}}": "None are running at the moment." if not placements else f"{len(placements)} running at the moment.",
                 "{{FAQ_HTML}}": faq_section(mg_faq, "Migrating off a retired AI model: frequently asked questions"), "{{FAQ_JSONLD}}": faq_jsonld(mg_faq),
                 "{{FOOTER_LINKS}}": footer_links(), "{{JSONLD}}": json.dumps(mg_ld, indent=2, ensure_ascii=False)}.items():
        mg_out = mg_out.replace(k, v)
    (ROOT / "migrate").mkdir(exist_ok=True)
    (ROOT / "migrate" / "index.html").write_text(mg_out)
    print(f"Built migrate/ with {len(rows_soon)} upcoming and {len(rows_gone)} past shutdowns, {len(placements)} sponsored placements")

    # Build sitemap: lastmod derived from git so it changes only when content does
    pages = [
        (SITE_URL, "1.0", "daily", lm(["graveyard.json", "template.html", "build.py"])),
        (SITE_URL + "layoffs/", "0.9", "weekly", lm(["layoffs.json", "layoffs-template.html"])),
        (SITE_URL + "coming-soon/", "0.8", "weekly", lm(["coming-soon.json", "coming-soon-template.html"])),
        (SITE_URL + "funding/", "0.8", "weekly", lm(["graveyard.json", "funding-template.html"])),
        (SITE_URL + "will-ai-take-my-job/", "0.9", "weekly", lm(JOB_RISK_SOURCES)),
        (SITE_URL + "api/", "0.6", "monthly", lm(["api/index.html"])),
        (SITE_URL + "about/", "0.5", "monthly", lm(["about/index.html"])),
        (SITE_URL + "embed/", "0.6", "weekly", lm(["embed.py", "embed-template.html", "graveyard.json", "layoffs.json"])),
        (SITE_URL + "migrate/", "0.7", "daily", lm(["coming-soon.json", "graveyard.json", "migrate.json"])),
        (SITE_URL + "privacy/", "0.3", "yearly", PRIVACY_UPDATED),
    ] + ([(SITE_URL + "newsletter/", "0.5", "weekly", datetime.utcnow().strftime("%Y-%m-%d"))] if NEWSLETTER_ENDPOINT else []) + [
    ]
    mods = entry_lastmod_map()
    for g_url, g_mod in build_guides(data, cs_data, killer_counts):
        pages.append((g_url, "", "", g_mod))
    report_url, report_mod = build_report(data, ldata, cs_data)
    pages.append((report_url, "", "", report_mod))
    build_play(data)
    pages.append((SITE_URL + "jobs/", "", "", lm(["layoffs.json"])))
    for r in job_pages:
        pages.append((f"{SITE_URL}jobs/{r}/", "", "", lm(["layoffs.json"])))
    pages.append((SITE_URL + "dead/", "", "", lm(["graveyard.json"])))
    pages.append((SITE_URL + "killed-by/", "", "", lm(["graveyard.json"])))
    for item in ordered:
        pages.append((product_url(item), "", "", mods.get(item["name"]) or item.get("dateAdded") or item["dateClose"]))
    for killer in (k for k in killer_pages if killer_counts[k] >= KILLER_INDEX_MIN):
        pages.append((f"{SITE_URL}killed-by/{killer_slug(killer)}/", "", "", max(mods.get(i["name"], "") for i in data if i["killedBy"] == killer) or lm(["graveyard.json"])))
    sitemap_urls = "\n".join(
        f"  <url>\n    <loc>{esc(url)}</loc>\n    <lastmod>{mod}</lastmod>\n  </url>"
        for url, prio, freq, mod in pages
    )
    sitemap_xml = f'''<?xml version="1.0" encoding="UTF-8"?>
<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
{sitemap_urls}
</urlset>
'''
    (ROOT / "sitemap.xml").write_text(sitemap_xml)

    print(f"Built index.html with {len(data)} entries")
    print("Generated sitemap.xml, robots.txt, feed.xml")

    # Hand-written pages: refresh the generated bits between markers so they can't drift from the rest of the site.
    fl = footer_links()
    latest = sorted(data, key=lambda i: (i.get("dateAdded") or i["dateClose"], i["dateClose"]), reverse=True)[:5]
    latest_html = ('<h2>Recently buried</h2><div class="related">'
                   + "".join(f'<a class="rel" href="{product_url(i)}"><b>{esc(i["name"])}</b><span>{fmt_month(i["dateClose"])}</span></a>' for i in latest)
                   + f'</div><p style="margin-top:1rem"><a href="/dead/">All {len(data)} tombstones, A-Z →</a></p>')
    slugs_json = json.dumps([[i.get("slug") or slugify(i["name"]), i["name"]] for i in data], ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    for rel in ("api/index.html", "about/index.html", "404.html"):
        page = ROOT / rel
        if not page.exists():
            continue
        src = page.read_text()
        out = re.sub(r"(<!--FOOTER_LINKS-->).*?(<!--/FOOTER_LINKS-->)", lambda m: m.group(1) + fl + m.group(2), src, count=1, flags=re.S)
        out = re.sub(r"(<!--SITE_HEAD-->).*?(<!--/SITE_HEAD-->)", lambda m: m.group(1) + SITE_HEAD + m.group(2), out, count=1, flags=re.S)
        out = re.sub(r"(<!--LATEST-->).*?(<!--/LATEST-->)", lambda m: m.group(1) + latest_html + m.group(2), out, count=1, flags=re.S)
        out = re.sub(r'(<script type="application/json" id="tombstones">).*?(</script>)', lambda m: m.group(1) + slugs_json + m.group(2), out, count=1, flags=re.S)
        if rel == "api/index.html":
            out = re.sub(r'"dateModified": "\d{4}-\d{2}-\d{2}"',
                         '"dateModified": "%s"' % max(lm(["graveyard.json"]), lm(["layoffs.json"]), lm(["coming-soon.json"])), out)
        if out != src:   # only touch the file when something changed, so its git lastmod stays honest
            page.write_text(out)

    # A literal {{PLACEHOLDER}} in a built page means a template gained a slot no caller fills.
    leftovers = [str(p.relative_to(ROOT)) for p in ROOT.glob("**/*.html")
                 if not p.name.endswith("template.html") and ".git" not in p.parts and re.search(r"\{\{[A-Z_]+\}\}", p.read_text())]
    if leftovers:
        print(f"\n✗ BUILD FAILED: unfilled template placeholders in {', '.join(sorted(leftovers)[:10])}")
        raise SystemExit(1)



if __name__ == "__main__":
    main()
