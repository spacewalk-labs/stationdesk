"""Two-second local spool collector and optional Slack sender."""
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import secrets
import shlex
import socket
import sqlite3
import stat
import sys
import threading
import urllib.error
import urllib.request

from cards import Cards, now


def slack_config():
    path = Path.home()/'.config/stationdesk/slack.env'
    if not path.exists():
        return {}
    env = {}
    for line in path.read_text().splitlines():
        line = line.strip().removeprefix('export ')
        if line and not line.startswith('#') and '=' in line:
            key, value = line.split('=',1)
            parts = shlex.split(value, comments=True)
            env[key.strip()] = ' '.join(parts)
    return env


def grace(env):
    return max(0,int(env.get('SLACK_GRACE_SECONDS','300')))


def ensure_spool(root):
    spool = Path(root)/'state/cards-spool'
    for name in ('tmp','new','bad'):
        (spool/name).mkdir(parents=True,exist_ok=True,mode=0o700)
    return spool


def ingest_token(root):
    path = Path(root)/'state/card-ingest.token'
    path.parent.mkdir(parents=True,exist_ok=True)
    try:
        fd = os.open(path, os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
        with os.fdopen(fd,'w') as handle:
            handle.write(secrets.token_urlsafe(32)+'\n')
    except FileExistsError:
        pass
    return path.read_text().strip()


def scan(cards, spool, delay=300):
    results = {}
    # UUID names carry no chronology; recovery must follow the fault published first.
    for path in sorted((spool/'new').iterdir(), key=lambda p: (p.lstat().st_mtime_ns, p.name)):
        try:
            # Refuse non-files without opening a producer FIFO and stalling the loop.
            if not stat.S_ISREG(path.lstat().st_mode):
                raise ValueError('Expected regular JSON file')
            # A writer account shares new/; never follow a link it swaps in after the lstat.
            fd = os.open(path, os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
            with os.fdopen(fd,'rb') as handle:
                payload = json.loads(handle.read())
            if payload.get('id')+'.json' != path.name:
                raise ValueError('Filename must match card id')
            status = cards.ingest(payload,delay)
            path.unlink()
        except sqlite3.Error:
            status = 'deferred'
        except (OSError,ValueError,TypeError,AttributeError) as error:
            target = spool/'bad'/(path.name+'.'+secrets.token_hex(4))
            try:
                path.rename(target)
                target.with_suffix(target.suffix+'.reason').write_text(type(error).__name__+'\n')
            except OSError:
                pass
            status = 'bad'
        results[status] = results.get(status,0)+1
    return results


def send_slack(cards, env):
    webhook = env.get('SLACK_WEBHOOK_URL','')
    token,channel = env.get('SLACK_BOT_TOKEN',''),env.get('SLACK_CHANNEL','')
    bot = bool(token and channel)
    if not webhook and not bot:
        return 0
    with cards.db() as db:
        row = db.execute('SELECT * FROM cards WHERE send_next_at<=? AND sent_at IS NULL ORDER BY first_at LIMIT 1',(now(),)).fetchone()
    if row is None:
        return 0
    card = cards.card(row)
    batch = [card]
    # Routine unit faults are one repair handoff, rather than one message per service.
    # Keep urgent pages and previously sent messages on their original delivery path.
    if card['level'] == 'normal' and card['group'].startswith('unit:') and not card['resolved_at'] and not card['slack_ts']:
        with cards.db() as db:
            batch = [cards.card(r) for r in db.execute('''SELECT * FROM cards
              WHERE send_next_at<=? AND sent_at IS NULL AND resolved_at IS NULL
                AND archived_at IS NULL AND "group" LIKE 'unit:%' AND slack_ts IS NULL
              ORDER BY first_at''', (now(),))]
        batch = [item for item in batch if item['level'] == 'normal']
    rendered = batch
    if card['slack_ts']:
        # Several cards may share one bot message. Recoveries redraw all its faults,
        # so recovering one service never erases another service's outstanding work.
        with cards.db() as db:
            rendered = [cards.card(r) for r in db.execute('''SELECT * FROM cards
              WHERE slack_ts=? AND slack_channel IS ? ORDER BY first_at''',
              (card['slack_ts'], card['slack_channel']))]
    if card['level'] == 'normal' and card['group'].startswith('unit:'):
        channel = env.get('SLACK_REPAIR_CHANNEL') or channel
    resolved = bool(card['resolved_at'])
    if resolved and not (bot and card['slack_ts']):
        # Recovery edits a message that was sent; it never posts a new one (nor a webhook follow-up).
        with cards.db() as db:
            db.execute('UPDATE cards SET send_next_at=NULL WHERE card_id=? AND resolved_at IS NOT NULL',(card['card_id'],))
        return 0
    def escape(value):
        return str(value).replace('&','&amp;').replace('<','&lt;').replace('>','&gt;')
    text = ('✅ Resolved: ' if resolved else '🔴 ') + escape(card['title'])
    repair = env.get('SLACK_REPAIR_MENTION','')
    if repair and card['group'].startswith('unit:') and not resolved:
        # Raw Slack markup (a user group tag, an emoji) that hands the fault to a repair agent.
        text = repair + ' 🔧 ' + escape(card['title']) + ' on ' + escape(socket.gethostname()) + ': please repair it.'
    if card['body']:
        text += '\n'+escape(card['body'])
    text += '\n'+escape(card['source'])+(' ×'+str(card['count']) if card['count']>1 else '')
    if len(rendered) > 1:
        outstanding = sum(not item['resolved_at'] and not item['archived_at'] for item in rendered)
        text = ((repair + ' ' if repair and outstanding else '') + '🔧 Infrastructure repair batch on '
                + escape(socket.gethostname()) + ': ' + str(outstanding) + ' unresolved.')
        for item in rendered:
            text += '\n' + ('✅ ' if item['resolved_at'] or item['archived_at'] else '• ') + escape(item['title'])
            if item['body']:
                text += '\n' + escape(item['body'])
            text += '\n' + escape(item['group']) + ' ×' + str(item['count'])
    payload = {'text':text}
    headers = {'Content-Type':'application/json'}
    if bot:
        # An edit needs the channel ID that chat.postMessage returned; SLACK_CHANNEL may be a name.
        method = 'chat.update' if card['slack_ts'] else 'chat.postMessage'
        url = 'https://slack.com/api/'+method
        payload['channel'] = card['slack_channel'] or channel if card['slack_ts'] else channel
        if method == 'chat.update':
            payload['ts'] = card['slack_ts']
        headers['Authorization'] = 'Bearer '+token
    else:
        url = webhook
    ok,ts,channel_id = False,None,None
    retry = 30*2**min(card['send_attempts'],6)
    claim_at = now()
    claimed_next = (datetime.now(timezone.utc)+timedelta(seconds=retry)).isoformat()
    claimed = []
    with cards.db() as db:
        # Persist the attempt and backoff before calling Slack: if disk is full or SQLite
        # cannot write, abort before posting instead of resending every 2s forever.
        for item in batch:
            cur = db.execute('''UPDATE cards SET send_next_at=?,send_attempts=send_attempts+1
               WHERE card_id=? AND sent_at IS NULL AND send_next_at<=?
                 AND (resolved_at IS NOT NULL)=? AND (archived_at IS NOT NULL)=?''',
               (claimed_next,item['card_id'],claim_at,int(bool(item['resolved_at'])),int(bool(item['archived_at']))))
            if cur.rowcount:
                claimed.append(item)
    if not claimed:
        return 0
    batch = claimed
    request = urllib.request.Request(url,data=json.dumps(payload).encode(),headers=headers)
    try:
        with urllib.request.urlopen(request,timeout=2) as response:
            ok = 200 <= response.status < 300
            if bot:
                result = json.load(response)
                ok = isinstance(result, dict) and result.get('ok') is True
                ts = result.get('ts') if isinstance(result, dict) else None
                channel_id = result.get('channel') if isinstance(result, dict) else None
    except urllib.error.HTTPError as error:
        if error.code == 429:
            try:
                retry = max(retry,int(error.headers.get('Retry-After','30')))
            except ValueError:
                pass
    except (OSError,ValueError):
        pass
    with cards.db() as db:
        for item in batch:
            current = db.execute('SELECT archived_at,resolved_at FROM cards WHERE card_id=?',(item['card_id'],)).fetchone()
            item_resolved = bool(item['resolved_at'])
            # A fault reopened during its recovery send: retain the newly scheduled alert.
            if current is None or item_resolved and not current['resolved_at']:
                continue
            # Recovery arriving during a post gets an update after that post succeeds.
            recovered = ok and current['resolved_at'] and not item_resolved
            next_at = now() if recovered else None if ok or current['archived_at'] else (datetime.now(timezone.utc)+timedelta(seconds=retry)).isoformat()
            if ok:
                db.execute('DELETE FROM quiet WHERE "group"=? AND episode_at=COALESCE((SELECT episode_at FROM cards WHERE card_id=?),?)',(item['group'],item['card_id'],item['first_at']))
            db.execute('''UPDATE cards SET sent_at=?,send_next_at=?,
               slack_ts=COALESCE(?,slack_ts),slack_channel=COALESCE(?,slack_channel),
               paged_at=COALESCE(paged_at,CASE WHEN ? THEN ? END) WHERE card_id=?''',
               (now() if ok and not recovered else None,next_at,ts,channel_id if isinstance(channel_id,str) else None,int(ok),now(),item['card_id']))
    return int(ok)


def start(root):
    cards = Cards(root)
    spool = ensure_spool(root)
    ingest_token(root)
    stop = threading.Event()
    def loop():
        ticks = 0
        while not stop.is_set():
            try:
                try:
                    env = slack_config()
                    delay = grace(env)
                except (OSError, ValueError) as error:
                    print('Slack config: '+type(error).__name__,file=sys.stderr)
                    env, delay = {}, 300
                scan(cards,spool,delay)
                send_slack(cards,env)
                if ticks%1800 == 0:
                    cards.sweep()
                    cards.digest()
                ticks += 1
            except (OSError,ValueError,sqlite3.Error) as error:
                # Never print payloads, prompts, webhook URLs or credentials.
                print('card collector: '+type(error).__name__,file=sys.stderr)
            stop.wait(2)
    threading.Thread(target=loop,name='card-collector',daemon=True).start()
    return stop
