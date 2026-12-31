import sys
from playwright.sync_api import sync_playwright
ids=["overview","terminal","paper_account","market_data","strategies","research","trades","risk","audit","operations","exchange_connections","account_permissions","capabilities"]
names=["Overview","Trading Terminal","PAPER Account","Market Intelligence","Strategy Lab","Research Lab","Performance Analytics","Risk Centre","Audit & Evidence","System Operations","Exchange Connections","Account & Permissions","Capability Map"]
sizes=[(1366,768,"1366")]+([(1024,768,"1024"),(768,1024,"768"),(390,844,"390")] if len(sys.argv)>1 else [])
errs=[]
with sync_playwright() as p:
    b=p.chromium.launch()
    for w,h,tag in sizes:
        pg=b.new_page(viewport={"width":w,"height":h})
        pg.on("pageerror",lambda e:errs.append(str(e)))
        pg.on("console",lambda m:errs.append("console:"+m.text) if m.type=="error" and "favicon" not in m.text else None)
        pg.goto("http://127.0.0.1:8788/dashboard");pg.wait_for_timeout(600)
        pg.fill("#username","operator");pg.fill("#password","fixture-pass");pg.click("#connectForm button");pg.wait_for_timeout(900)
        for i,n in zip(ids,names):
            pg.evaluate("n=>[...document.querySelectorAll('#nav button')].find(x=>x.getAttribute('aria-label')===n).click()",n)
            pg.wait_for_timeout(350)
            ov=pg.evaluate("()=>document.documentElement.scrollWidth>window.innerWidth+2")
            if ov:errs.append(f"HORIZONTAL OVERFLOW {tag} {i}")
            pg.screenshot(path=f"/home/claude/shots/{tag}_{i}.png",full_page=(tag!="1366"))
        pg.close()
    b.close()
print("errors:",errs or "none")
