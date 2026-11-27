from __future__ import annotations

import asyncio
import os
import re
from dataclasses import replace
from datetime import date, datetime, timedelta
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from .domain import DomainError, Event, LoginRequired, Member
from .store import Store


class DemoAdapter:
    listing_complete = True
    """Synthetic per-user data. Never contacts myClub; deliberately explicit in UI."""
    def __init__(self,store: Store):
        self.store=store
        self.data: dict[str,Event]={}
        self.submissions=0

    async def members(self,user):
        self.store.load_state(user)
        return [Member('demo-member','Demo Child')]

    async def event(self,user,member,event):
        await self.members(user)
        if member!='demo-member' or event!='demo-training':
            raise DomainError('Unknown member or event.')
        day=date.today()+timedelta(days=7)
        return self.data.setdefault(user,Event('demo-training',member,'DEMO training',f'{day}T18:30:00+02:00',f'{day}T20:15:00+02:00','DEMO field','unanswered',True))

    async def events(self,user,member,start,end):
        event=await self.event(user,member,'demo-training')
        return [event] if start<=date.fromisoformat(event.starts_at[:10])<=end else []

    async def submit(self,user,member,event,target,expected=None):
        old=await self.event(user,member,event)
        self.submissions+=1
        self.data[user]=replace(old,attendance=target)

    async def verify(self,user,member,event):
        return await self.event(user,member,event)

    async def disconnect(self,user):
        self.data.pop(user,None)

    async def close(self):
        pass


# Extract rendered event-card fields only. Never inspect cookies, page JS state or credentials.
CARD_SCRIPT = r'''() => {
 const ids = [...new Set([...document.querySelectorAll('a[href]')].map(a =>
   (a.getAttribute('href')||'').match(/^\/flow\/events\/(\d+)\/edit(?:\?|$)/)?.[1]).filter(Boolean))];
 return ids.map(id => {
  let a=[...document.querySelectorAll('a[href]')].find(a=>(a.getAttribute('href')||'').startsWith('/flow/events/'+id+'/edit'));
  let p=a.parentElement, card=null;
  while(p && p!==document.body){
   const eventIds=new Set([...p.querySelectorAll('a[href]')].map(a=>(a.getAttribute('href')||'').match(/^\/flow\/events\/(\d+)\/edit/)?.[1]).filter(Boolean));
   if(eventIds.size>1) break;
   if(/\b\d{1,2}:\d{2}(?:\s*[-–]\s*\d{1,2}:\d{2})?/.test(p.innerText) && /\b\d{1,2}\.\d{1,2}\./.test(p.innerText)) {card=p;break;}
   p=p.parentElement;
  }
  if(!card) return {id,error:'Event card boundary not recognized'};
  const links=[...card.querySelectorAll('a[href]')].filter(a=>(a.getAttribute('href')||'').startsWith('/flow/events/'+id+'/edit'));
  const yes=links.find(a=>a.textContent.trim()==='Osallistun');
  const no=links.find(a=>a.textContent.trim()==='En osallistu');
  const activeYes=!!yes?.classList.contains('btn-success');
  const activeNo=!!no && (no.classList.contains('btn-danger') || no.classList.contains('btn-success'));
  return {id,text:card.innerText,yes:!!yes,no:!!no,activeYes,activeNo};
 });
}'''


MEMBER_TOGGLE_SELECTOR = 'a[data-toggle="dropdown"], button[data-toggle="dropdown"], a[data-bs-toggle="dropdown"], button[data-bs-toggle="dropdown"], a[aria-haspopup], button[aria-haspopup], a[href="#"]'
# Icons rendered with CSS ::before are not DOM text. Identify the toggle from
# its nearest common dropdown ancestor with actual safe member-switch links.
MEMBER_MENU_SCRIPT = r'''selector => {
 const visible = e => e.getClientRects().length > 0 &&
   getComputedStyle(e).visibility !== 'hidden' && getComputedStyle(e).display !== 'none';
 const toggles = [...document.querySelectorAll(selector)].filter(visible);
 const links = [...document.querySelectorAll('a[href]')].filter(a => {
   try {
     const u = new URL(a.getAttribute('href'), 'https://ppj.myclub.fi');
     return u.protocol === 'https:' && u.hostname === 'ppj.myclub.fi' &&
       u.pathname === '/flow/select_account' && /^[0-9]+$/.test(u.searchParams.get('id') || '');
   } catch { return false; }
 });
 const selected = new Set();
 for (const member of links) {
   for (let parent=member.parentElement; parent && parent!==document.body; parent=parent.parentElement) {
     if (!parent.classList.contains('dropdown')) continue;
     const nearby=toggles.filter(toggle => parent.contains(toggle));
     nearby.forEach(toggle=>selected.add(toggle));
     break; // Never ascend beyond the nearest real dropdown container.
   }
 }
 const all=[...document.querySelectorAll(selector)];
 return {indices:[...selected].map(toggle=>all.indexOf(toggle)),
   passwordVisible:[...document.querySelectorAll('input[type="password"]')].some(visible)};
}'''


class PlaywrightAdapter:
    listing_complete = False
    """Experimental PPJ DOM adapter. Live writes disabled until operator validates it."""
    def __init__(self,store: Store,*,live_writes: bool=False,headed_login: bool=False):
        self.store,self.live_writes=store,live_writes
        self.headed_login=headed_login
        self.runtime=None
        self.browser=None
        self.login_browser=None
        self.logins: dict[str,tuple] = {}

    async def _browser(self):
        if self.browser is None:
            from playwright.async_api import async_playwright
            self.runtime=await async_playwright().start()
            self.browser=await self.runtime.chromium.launch(headless=True, chromium_sandbox=True, executable_path=os.environ.get("CHROMIUM_EXECUTABLE_PATH"))
        return self.browser

    async def _context(self,state=None,*,headed=False):
        browser=await self._browser()
        if headed:
            if self.login_browser is None:
                self.login_browser=await self.runtime.chromium.launch(headless=False,chromium_sandbox=True,executable_path=os.environ.get('CHROMIUM_EXECUTABLE_PATH'))
            browser=self.login_browser
        context=await browser.new_context(storage_state=state,viewport={'width':900 if headed else 1280,'height':1100},locale='fi-FI',timezone_id='Europe/Helsinki',accept_downloads=False,service_workers='block')
        async def restrict(route):
            req=route.request
            parsed=urlsplit(req.url)
            if req.is_navigation_request() and req.frame==req.frame.page.main_frame and (parsed.scheme!='https' or parsed.hostname not in {'ppj.myclub.fi','id.myclub.fi'}):
                await route.abort()
            else:
                await route.continue_()
        await context.route('**/*',restrict)
        return context

    async def _open(self,user):
        context=await self._context(self.store.load_state(user))
        page=await context.new_page()
        try:
            await page.goto('https://ppj.myclub.fi/flow/events',wait_until='domcontentloaded')
            await self._signed_in(page)
            return context,page
        except BaseException:
            await context.close()
            raise

    async def _signed_in(self,page):
        if await page.locator('input[type="password"]:visible').count():
            raise LoginRequired('myClub login expired or is incomplete. Finish signing in or reconnect in the account portal.')
        # Wait for a positive account-control signal, not an arbitrary header link.
        # An ambiguous signal is deliberately returned early and rejected below.
        try:
            await page.wait_for_function(
                'selector => { const result = ('+MEMBER_MENU_SCRIPT+')(selector); return result.passwordVisible || result.indices.length > 0; }',
                arg=MEMBER_TOGGLE_SELECTOR,timeout=10000)
        except Exception:
            raise DomainError('Could not identify the signed-in myClub member menu. No account state was saved.') from None
        result=await page.evaluate(MEMBER_MENU_SCRIPT,MEMBER_TOGGLE_SELECTOR)
        if result['passwordVisible']:
            raise LoginRequired('myClub login expired or is incomplete. Finish signing in or reconnect in the account portal.')
        if len(result['indices'])!=1:
            raise DomainError('Could not uniquely identify the signed-in myClub member menu. No account state was saved.')
        return page.locator(MEMBER_TOGGLE_SELECTOR).nth(result['indices'][0])

    async def _members(self,page):
        menu=await self._signed_in(page)
        await menu.click()
        try:
            dropdown=menu.locator("xpath=ancestor::*[contains(concat(' ', normalize-space(@class), ' '), ' dropdown ')][1]")
            anchors=dropdown.locator('a[href*="/flow/select_account?"]')
            await anchors.first.wait_for(state='visible')
            rows=await anchors.evaluate_all("els => els.map(a=>({name:a.innerText,href:a.getAttribute('href')}))")
            members=[]
            for row in rows:
                match=re.search(r'[?&]id=(\d+)',row['href'])
                parsed=urlsplit(row['href'])
                if match and parsed.hostname in (None,'ppj.myclub.fi'):
                    members.append(Member(match.group(1),row['name'].strip()))
            if len({m.name for m in members}) != len(members):
                raise DomainError('Duplicate member names are unsupported until selected numeric identity can be verified.')
            if not members:
                raise DomainError('No PPJ members could be verified.')
            return members
        finally:
            await menu.click()

    async def _select(self,page,member):
        if not re.fullmatch(r"[0-9]+", member):
            raise DomainError("Invalid PPJ member ID.")
        members=await self._members(page)
        if member not in {m.id for m in members}:
            raise DomainError('Member is not available in this myClub account.')
        menu=await self._signed_in(page)
        await menu.click()
        dropdown=menu.locator("xpath=ancestor::*[contains(concat(' ', normalize-space(@class), ' '), ' dropdown ')][1]")
        link=dropdown.locator('a[href*="/flow/select_account?"]').filter(has_text=next(m.name for m in members if m.id==member))
        # Match numeric member ID as well as name; names alone need not be unique.
        links=await link.all()
        chosen=None
        for candidate in links:
            if re.search(r'[?&]id='+re.escape(member)+r'(?:&|$)',await candidate.get_attribute('href') or ''):
                chosen=candidate
                break
        if chosen is None:
            raise DomainError('Member switch control was not uniquely found.')
        await chosen.click()
        await self._signed_in(page)
        # Verify selected identity by opening its menu and comparing the active menu text.
        current=(await (await self._signed_in(page)).inner_text()).replace('','').strip()
        if current!=next(m.name for m in members if m.id==member):
            raise DomainError('Selected member could not be verified.')

    @staticmethod
    def _parse(card,member,first,last):
        if card.get('error'):
            raise DomainError('PPJ page structure is unsupported. No action performed.')
        text=card['text']
        lines=[re.sub(r'[\uf000-\uf8ff]','',s).strip() for s in text.splitlines() if s.strip()]
        # Strictly supported language/type: a training card, not course purchase or gala.
        if not any('Treenit / Training' in line for line in lines):
            return None
        dm=re.search(r'\b(\d{1,2})\.(\d{1,2})\.',text)
        tm=re.search(r'\b(\d{1,2}:\d{2})\s*[-–]\s*(\d{1,2}:\d{2})',text)
        if not dm or not tm:
            raise DomainError('Training date or time could not be verified.')
        matches=[]
        for year in range(first.year,last.year+1):
            try:
                day=date(year,int(dm[2]),int(dm[1]))
                if first<=day<=last: matches.append(day)
            except ValueError: pass
        if len(matches)!=1: return None
        day=matches[0]
        pos=next(i for i,line in enumerate(lines) if 'Treenit / Training' in line)
        # Current observed card layout: name, group, location. Fail closed when incomplete.
        if len(lines)<=pos+2:
            raise DomainError('Training venue could not be verified.')
        location=lines[pos+2]
        if not location or location.isdigit():
            raise DomainError('Training venue could not be verified.')
        tz=ZoneInfo('Europe/Helsinki')
        start=datetime.combine(day,datetime.strptime(tm[1],'%H:%M').time(),tzinfo=tz)
        end=datetime.combine(day,datetime.strptime(tm[2],'%H:%M').time(),tzinfo=tz)
        if end<=start:
            raise DomainError('Unsupported overnight training.')
        if card['activeYes'] and card['activeNo']:
            raise DomainError('Conflicting attendance indicators.')
        state='yes' if card['activeYes'] else 'no' if card['activeNo'] else 'unanswered'
        deadline_match=re.search(r'Ilmoittautuminen päättyy\s*(\d{1,2}\.\d{1,2}\.\d{4}\s+\d{1,2}:\d{2})',text)
        deadline=None
        if deadline_match:
            deadline=datetime.strptime(deadline_match[1],'%d.%m.%Y %H:%M').replace(tzinfo=tz).isoformat()
        now=datetime.now(tz)
        opened=bool(card['yes'] and card['no'] and 'Ilmoittautuminen päättynyt' not in text and start>now and (not deadline or datetime.fromisoformat(deadline)>now))
        return Event(card['id'],member,'Treenit / Training',start.isoformat(),end.isoformat(),location,state,opened,deadline)

    async def members(self,user):
        context,page=await self._open(user)
        try: return await self._members(page)
        finally: await context.close()

    async def _cards(self,page,member,first,last):
        # PPJ loads additional cards as the list scrolls. Require a stable bottom before
        # returning; cap work rather than silently claiming a complete partial list.
        seen=None
        for _ in range(20):
            rows=await page.evaluate(CARD_SCRIPT)
            ids=tuple(r['id'] for r in rows)
            if ids and ids==seen:
                return [e for r in rows if (e:=self._parse(r,member,first,last)) is not None]
            seen=ids
            await page.evaluate('() => window.scrollTo(0, document.body.scrollHeight)')
            await page.wait_for_timeout(600)
        raise DomainError('Could not establish a complete training list. Narrow the date range or inspect myClub manually.')

    async def events(self,user,member,start,end):
        context,page=await self._open(user)
        try:
            await self._select(page,member)
            result=await self._cards(page,member,start,end)
            await self._refresh_state(user,context)
            return result
        finally: await context.close()

    async def event(self,user,member,event):
        if not re.fullmatch(r"[0-9]+",event):
            raise DomainError("Invalid PPJ event ID.")
        # MVP previews only upcoming 31 days. Prevent numeric IDs for unseen other events.
        today=datetime.now(ZoneInfo('Europe/Helsinki')).date()
        matches=[e for e in await self.events(user,member,today,today+timedelta(days=30)) if e.id==event]
        if len(matches)!=1:
            raise DomainError('Training not found in the next 31 days for this member.')
        return matches[0]

    async def submit(self,user,member,event,target,expected=None):
        if not re.fullmatch(r"[0-9]+", event) or target not in ("yes", "no"):
            raise DomainError("Invalid PPJ event or target.")
        if not self.live_writes:
            raise DomainError('Live writes are disabled until the PPJ adapter passes deployment acceptance.')
        context,page=await self._open(user)
        try:
            await self._select(page,member)
            await self._cards(page,member,datetime.now(ZoneInfo('Europe/Helsinki')).date(),datetime.now(ZoneInfo('Europe/Helsinki')).date()+timedelta(days=30))
            today=datetime.now(ZoneInfo('Europe/Helsinki')).date()
            latest=[e for r in await page.evaluate(CARD_SCRIPT) if (e:=self._parse(r,member,today,today+timedelta(days=30))) is not None and e.id==event]
            if len(latest)!=1 or expected is None or latest[0].fingerprint()!=expected.fingerprint() or not latest[0].registration_open:
                raise DomainError('Training changed immediately before submission. No click performed.')
            label='Osallistun' if target=='yes' else 'En osallistu'
            link=page.locator(f'a[href^="/flow/events/{event}/edit"]').filter(has_text=re.compile('^'+re.escape(label)+'$'))
            if await link.count()!=1:
                raise DomainError('Attendance control was not uniquely found.')
            await link.click()
            # No assumption that click success means persistence; Service calls verify next.
            await self._refresh_state(user,context)
        finally: await context.close()

    async def verify(self,user,member,event):
        # New context + navigation: no reliance on optimistic DOM from the click.
        return await self.event(user,member,event)

    async def _refresh_state(self,user,context):
        state=await context.storage_state(indexed_db=True)
        import json
        self.store.db.execute('UPDATE connections SET state=? WHERE user=?',(self.store.cipher.encrypt(json.dumps(state).encode()),user))

    async def start_login(self,user):
        await self.cancel_login(user)
        context=await self._context(headed=self.headed_login)
        page=await context.new_page()
        await page.goto('https://ppj.myclub.fi/flow/',wait_until='domcontentloaded')
        self.logins[user]=(context,page,asyncio.get_running_loop().time()+600)

    async def login_page(self,user):
        login=self.logins.get(user)
        if not login or asyncio.get_running_loop().time()>login[2]:
            await self.cancel_login(user)
            raise DomainError('Login window expired. Start again.')
        return login[1]

    async def finish_login(self,user):
        page=await self.login_page(user)
        await self._signed_in(page)
        state=await page.context.storage_state(indexed_db=True)
        self.store.save_state(user,state)
        await self.cancel_login(user)

    async def cancel_login(self,user):
        login=self.logins.pop(user,None)
        if login: await login[0].close()

    async def disconnect(self,user):
        await self.cancel_login(user)

    async def close(self):
        for user in list(self.logins): await self.cancel_login(user)
        if self.login_browser: await self.login_browser.close()
        if self.browser: await self.browser.close()
        if self.runtime: await self.runtime.stop()
