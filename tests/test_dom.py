import os
import pytest
from playwright.async_api import async_playwright
from myclub_mcp.adapters import CARD_SCRIPT,PlaywrightAdapter
from datetime import date

@pytest.mark.skipif(os.environ.get("RUN_BROWSER_TESTS")!="1", reason="Requires browser runtime with process/socket permissions; RUN_BROWSER_TESTS=1 enables it")
@pytest.mark.asyncio
async def test_actual_card_javascript_and_parse():
    async with async_playwright() as p:
        browser=await p.chromium.launch(executable_path=os.environ.get('CHROMIUM_EXECUTABLE_PATH') or __import__('shutil').which('chromium'),headless=True)
        page=await browser.new_page()
        await page.set_content('''<main><article><div>to 12.11.</div><div>18:30 - 20:15</div><div>Treenit / Training</div><div>PPJ Eira 2014</div><div>Intersport Areena TN</div><div>Ilmoittautuminen päättyy</div><div>11.11.2026 21:00</div><a class="btn btn-success" href="/flow/events/11503935/edit?indication=yes">Osallistun</a><a class="btn btn-light" href="/flow/events/11503935/edit">En osallistu</a></article></main>''')
        cards=await page.evaluate(CARD_SCRIPT)
        assert len(cards)==1
        event=PlaywrightAdapter._parse(cards[0],'member',date(2026,11,1),date(2026,11,30))
        assert event.id=='11503935'
        assert event.attendance=='yes'
        assert event.location=='Intersport Areena TN'
        assert event.starts_at=='2026-11-12T18:30:00+02:00'
        await browser.close()


def test_card_script_compiles_and_reads_synthetic_dom():
    import subprocess
    # Real JS compilation/execution with a tiny synthetic DOM contract. This does
    # not claim real browser compatibility; the optional test above does that.
    script='''
    const card={innerText:'to 12.11.\\n18:30 - 20:15\\nTreenit / Training\\nPPJ Eira 2014\\nIntersport Areena TN',parentElement:null};
    const a={getAttribute:()=>'/flow/events/11503935/edit',textContent:'Osallistun',classList:{contains:x=>x==='btn-success'},parentElement:card};
    card.querySelectorAll=()=>[a];
    global.document={querySelectorAll:()=>[a],body:{}};
    const result=('''+CARD_SCRIPT+''')();
    if(result.length!==1 || result[0].id!=='11503935' || !result[0].activeYes) process.exit(1);
    '''
    subprocess.run(['node','-e',script],check=True,capture_output=True)
