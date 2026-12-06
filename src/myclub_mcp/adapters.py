from __future__ import annotations

import asyncio
import os
import re
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta
from urllib.parse import parse_qs, urlsplit
from zoneinfo import ZoneInfo

from .domain import DomainError, Event, LoginRequired, Member
from .errors import AppError
from .store import Store


def _minutes(value: str) -> int:
    hour, minute = map(int, value.split(':'))
    return hour * 60 + minute


def _timezone_offset(text: str) -> str:
    match = re.search(r'GMT([+-])(\d{1,2})(?::?(\d{2}))?', text)
    if not match:
        return '+02:00'
    sign, hours, minutes = match.group(1), match.group(2).zfill(2), (match.group(3) or '00')
    return f'{sign}{hours}:{minutes}'


def _event_from_row(row: dict, first: date, last: date) -> Event | None:
    if row.get('error'):
        raise DomainError(str(row['error']))
    text = row.get('text') or ''
    lines = [re.sub(r'[\uf000-\uf8ff]', '', line).strip() for line in text.replace('\t', '\n').splitlines() if line.strip()]
    joined = ' '.join(lines)
    m = re.search(r'\b(?:ma|ti|ke|to|pe|la|su)\s+(\d{1,2})\.(\d{1,2})\.', joined, re.IGNORECASE)
    if not m:
        raise DomainError('Event card boundary not recognized.')
    day, month = int(m.group(1)), int(m.group(2))
    times = re.findall(r'\b(\d{1,2}:\d{2})(?:\s*[-–]\s*(\d{1,2}:\d{2}))?', joined)
    if not times:
        raise DomainError('Event card boundary not recognized.')
    start, finish = times[0][0], times[0][1] or times[0][0]
    if _minutes(finish) <= _minutes(start):
        finish = start
    candidates = [datetime(year, month, day, *map(int, start.split(':'))) for year in range(first.year, last.year + 2)]
    on_day = [value for value in candidates if first <= value.date() <= last]
    offset = _timezone_offset(joined)
    try:
        trust = next(datetime.fromisoformat(line) for line in lines if 'GMT' in line and re.search(r'\d{4}', line))
        today = trust.date()
        annual = [value for value in candidates if value.date() == today or first <= value.date() <= last]
        chosen = annual[0] if annual else candidates[0]
    except (StopIteration, ValueError):
        chosen = on_day[0] if on_day else candidates[0]
    if chosen.date() > last or chosen.date() < first:
        return None
    starts = chosen.strftime('%Y-%m-%dT%H:%M:00') + offset
    ends = chosen.replace(hour=int(finish.split(':')[0]), minute=int(finish.split(':')[1])).strftime('%Y-%m-%dT%H:%M:00') + offset
    idx = next((i for i, line in enumerate(lines) if re.search(r'\bPPJ\b', line)), None)
    if idx is None or idx == 0 or idx + 1 >= len(lines):
        raise AppError('PAGE_UNSUPPORTED', 'Could not establish a complete training list.', next='Retry once; report the affected page if it persists.')
    name, location = lines[idx - 1], lines[idx + 1]
    if row.get('activeYes') and row.get('activeNo'):
        raise DomainError('Conflicting attendance indicators.')
    eid = row.get('id') or joined
    attendance = 'yes' if row.get('activeYes') else 'no' if row.get('activeNo') else 'unanswered'
    deadline_match = re.search(r'Ilmoittautuminen päättyy\s*(\d{1,2}\.\d{1,2}\.\d{4}\s+\d{1,2}:\d{2})', joined)
    deadline = None
    if deadline_match:
        deadline = datetime.strptime(deadline_match[1], '%d.%m.%Y %H:%M').strftime('%Y-%m-%dT%H:%M:00') + offset
    opened = bool(row.get('yes') and row.get('no') and 'Ilmoittautuminen päättynyt' not in joined)
    return Event(str(eid), '', name, starts, ends, location, attendance, opened, deadline)


def classify_card(row: dict, first: date, last: date) -> list[dict]:
    try:
        event = _event_from_row(row, first, last)
    except DomainError as exc:
        return [{'event': None, 'warning': {'card_id': row.get('id'), 'reason': str(exc)}}]
    return [{'event': event, 'warning': None}] if event else []


@dataclass
class EventsListing:
    events: list[Event] = field(default_factory=list)
    warnings: list[dict] = field(default_factory=list)
    complete: bool = False
    notice: str = ''


def summarize_cards(rows: list[dict], first: date, last: date) -> EventsListing:
    listing = EventsListing()
    saw_after = False
    for row in rows:
        text = row.get('text') or ''
        for parsed in classify_card(row, first, last):
            if parsed['event'] is not None:
                listing.events.append(parsed['event'])
            elif parsed['warning']:
                listing.warnings.append(parsed['warning'])
        m = re.search(r'\b(?:ma|ti|ke|to|pe|la|su)\s+(\d{1,2})\.(\d{1,2})\.', text, re.IGNORECASE)
        if m:
            for year in range(first.year, last.year + 2):
                try:
                    if datetime(year, int(m.group(2)), int(m.group(1))).date() > last:
                        saw_after = True
                        break
                except ValueError:
                    pass
    listing.complete = saw_after and not listing.warnings
    listing.notice = '' if listing.complete else 'Results may be partial. The full schedule could not be verified.'
    return listing


def parse_member_rows(rows: list[dict]) -> list[Member]:
    members = []
    for row in rows:
        parsed = urlsplit(row.get('href') or '')
        values = parse_qs(parsed.query)
        identifier = (values.get('id') or [None])[0]
        if identifier and parsed.hostname in (None, 'ppj.myclub.fi'):
            members.append(Member(str(identifier), (row.get('name') or '').strip()))
    names = [m.name for m in members]
    if not members or len(set(names)) != len(names):
        raise AppError('MEMBER_NOT_UNIQUE', 'No PPJ members could be verified.', next='Reconnect myClub, then list members again.')
    return members


def parse_event_detail_panes(event_id: str, panes: list[dict]) -> dict:
    info_text = next((p.get('text') or '' for p in panes if (p.get('id') or '').startswith('info-tab-')), '')
    ind_text = next((p.get('text') or '' for p in panes if (p.get('id') or '').startswith('indications-tab-')), '')
    extra_text = next((p.get('text') or '' for p in panes if (p.get('id') or '').startswith('extra_info-tab-')), '')

    info_lines = [re.sub(r'\s+', ' ', line).strip() for line in info_text.splitlines() if line.strip()]
    category = info_lines[0] if info_lines else None
    venue_address = re.sub(r'\s*Näytä web-linkki\s*$', '', info_lines[1]).strip() if len(info_lines) > 1 else None
    desc_lines = [
        line for line in info_lines[2:]
        if not re.match(r'^\d{1,2}\.\d{1,2}\.\d{4}\s+\d{1,2}:\d{2}', line)
    ]
    description = '\n'.join(desc_lines) if desc_lines else None

    going_m = re.search(r'Osallistuu\s*\((\d+)\)', ind_text)
    not_going_m = re.search(r'Ei osallistu\s*\((\d+)\)', ind_text)
    going_count = int(going_m.group(1)) if going_m else None
    not_going_count = int(not_going_m.group(1)) if not_going_m else None

    extra_lines = [re.sub(r'\s+', ' ', line).strip() for line in extra_text.splitlines() if line.strip()]
    comment = None
    if 'Poissaolon syy' in extra_lines:
        idx = extra_lines.index('Poissaolon syy')
        for candidate in extra_lines[idx + 1:]:
            if candidate in ('Muokkaa', '-', ''):
                continue
            comment = candidate
            break

    return {
        'id': event_id,
        'category': category,
        'venue_address': venue_address,
        'description': description,
        'going_count': going_count,
        'not_going_count': not_going_count,
        'comment': comment,
    }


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

    async def event_details(self,user,member,event):
        ev=await self.event(user,member,event)
        return {'id':ev.id,'member_id':ev.member_id,'name':ev.name,'starts_at':ev.starts_at,'ends_at':ev.ends_at,
                'location':ev.location,'attendance':ev.attendance,'registration_open':ev.registration_open,'deadline':ev.deadline,
                'category':'DEMO','venue_address':'DEMO field','description':'Synthetic demo training.',
                'going_count':10,'not_going_count':2,'comment':None}

    async def submit(self,user,member,event,target,expected=None,*,comment: str | None=None):
        old=await self.event(user,member,event)
        self.submissions+=1
        self.last_comment=comment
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
    def __init__(self,store: Store,*,live_writes: bool=False,headed_login: bool=False,runtime=None):
        self.store,self.live_writes=store,live_writes
        self.headed_login=headed_login
        self.runtime_config=runtime
        self.listing_warnings: list[dict]=[]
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
        try:
            menu=await self._signed_in(page)
            await menu.click()
            try:
                dropdown=menu.locator("xpath=ancestor::*[contains(concat(' ', normalize-space(@class), ' '), ' dropdown ')][1]")
                anchors=dropdown.locator('a[href*="/flow/select_account?"]')
                await anchors.first.wait_for(state='visible')
                rows=await anchors.evaluate_all("els => els.map(a=>({name:a.innerText,href:a.getAttribute('href')}))")
                if rows:
                    return parse_member_rows(rows)
            finally:
                await menu.click()
        except LoginRequired:
            raise
        except Exception:
            pass
        links=await page.eval_on_selector_all('a[href*="select_account"]','els => els.map(e => ({name: e.textContent.trim(), href: e.getAttribute("href")}))')
        members=parse_member_rows(links)
        if len(members)==1:
            return members
        raise AppError('MEMBER_NOT_UNIQUE','Member menu could not be verified.',next='Reconnect myClub, then list members again.')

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

    async def _cards(self,page,member,first,last) -> EventsListing:
        # PPJ loads additional cards as the list scrolls. Require a stable bottom before
        # returning; cap work rather than silently claiming a complete partial list.
        seen=None
        for _ in range(20):
            rows=await page.evaluate(CARD_SCRIPT)
            ids=tuple(r['id'] for r in rows)
            if ids and ids==seen:
                listing=summarize_cards(rows,first,last)
                # Pure parsing does not know the member id; bind it before the service compares identities.
                listing.events=[replace(event,member_id=member) for event in listing.events]
                return listing
            seen=ids
            await page.evaluate('() => window.scrollTo(0, document.body.scrollHeight)')
            await page.wait_for_timeout(600)
        raise AppError('PAGE_UNSUPPORTED','Could not establish a complete training list. Narrow the date range or inspect myClub manually.',next='Retry once; if it persists, report the affected page.')

    async def events(self,user,member,start,end):
        context,page=await self._open(user)
        try:
            await self._select(page,member)
            listing=await self._cards(page,member,start,end)
            self.listing_complete=listing.complete
            self.listing_warnings=listing.warnings
            await self._refresh_state(user,context)
            return listing.events
        finally: await context.close()

    async def event(self,user,member,event):
        if not re.fullmatch(r"[0-9]+",event):
            raise DomainError("Invalid PPJ event ID.")
        # MVP previews only upcoming 31 days. Prevent numeric IDs for unseen other events.
        today=datetime.now(ZoneInfo('Europe/Helsinki')).date()
        matches=[e for e in await self.events(user,member,today,today+timedelta(days=30)) if e.id==event]
        if len(matches)!=1:
            raise AppError('CONNECTION_CHANGED','Training not found in the next 31 days for this member.',next='List events again and use the new event id.')
        return matches[0]

    async def event_details(self,user,member,event):
        if not re.fullmatch(r"[0-9]+",event) or not re.fullmatch(r"[0-9]+",member):
            raise DomainError("Invalid PPJ member or event ID.")
        context,page=await self._open(user)
        try:
            await self._select(page,member)
            await page.goto(f'https://ppj.myclub.fi/flow/events/{event}',wait_until='domcontentloaded')
            await self._signed_in(page)
            panes=await page.evaluate('''() => [...document.querySelectorAll('.tab-pane')].map(p => ({id: p.id, text: (p.innerText || p.textContent || '').trim()}))''')
            if not panes:
                raise AppError('PAGE_UNSUPPORTED','Could not load event details from myClub.',next='List events again or open myClub directly.')
            parsed=parse_event_detail_panes(event,panes)
            parsed['member_id']=member
            await self._refresh_state(user,context)
            return parsed
        finally: await context.close()

    async def submit(self,user,member,event,target,expected=None,*,comment: str | None=None):
        if not re.fullmatch(r"[0-9]+", event) or target not in ("yes", "no", "unanswered"):
            raise DomainError("Invalid PPJ event or target.")
        writes = self.runtime_config.live_writes if self.runtime_config is not None else self.live_writes
        if not writes:
            raise DomainError('Live writes are disabled until the PPJ adapter passes deployment acceptance.')
        context,page=await self._open(user)
        try:
            await self._select(page,member)
            today=datetime.now(ZoneInfo('Europe/Helsinki')).date()
            await self._cards(page,member,today,today+timedelta(days=30))
            listing=summarize_cards(await page.evaluate(CARD_SCRIPT),today,today+timedelta(days=30))
            latest=[replace(e,member_id=member) for e in listing.events if e.id==event]
            if len(latest)!=1 or expected is None or latest[0].fingerprint()!=expected.fingerprint() or not latest[0].registration_open:
                raise DomainError('Training changed immediately before submission. No click performed.')
            if target=='unanswered':
                label='Osallistun' if expected.attendance=='yes' else 'En osallistu'
            else:
                label='Osallistun' if target=='yes' else 'En osallistu'
            link=page.locator(f'a[href^="/flow/events/{event}/edit"]').filter(has_text=re.compile('^'+re.escape(label)+'$'))
            if await link.count()!=1:
                raise DomainError('Attendance control was not uniquely found.')
            async with page.expect_response(
                lambda r: f'/flow/events/{event}/edit' in r.url and r.request.resource_type in ('document', 'xhr', 'fetch'),
                timeout=10000,
            ) as resp_info:
                await link.click()
            resp = await resp_info.value
            if resp.status >= 400:
                raise DomainError(f'myClub rejected attendance update (HTTP {resp.status}).')
            modal_form = page.locator(f'#event-modal form[action="/flow/events/{event}"]')
            try:
                await modal_form.wait_for(state='visible', timeout=1500)
            except Exception:
                modal_form = None
            if modal_form is not None:
                if comment:
                    textarea = modal_form.locator('textarea[name="participation[comment]"]')
                    if await textarea.count() == 1:
                        await textarea.fill(comment)
                save_btn = modal_form.locator('.modal-footer button, .modal-footer input[type="submit"]').filter(has_text=re.compile(r'Tallenna|Save'))
                if await save_btn.count() == 0:
                    save_btn = modal_form.locator('.modal-footer [type="submit"]')
                if await save_btn.count() != 1:
                    raise DomainError('Attendance modal save button was not uniquely found.')
                async with page.expect_response(
                    lambda r: f'/flow/events/{event}' in r.url and r.request.method in ('POST', 'PATCH', 'PUT') and r.request.resource_type in ('document', 'xhr', 'fetch'),
                    timeout=10000,
                ) as save_info:
                    await save_btn.click()
                save_resp = await save_info.value
                if save_resp.status >= 400:
                    raise DomainError(f'myClub rejected attendance update (HTTP {save_resp.status}).')
            try:
                await page.wait_for_load_state('networkidle', timeout=5000)
            except Exception:
                pass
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
