import datetime as dt
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from zoneinfo import ZoneInfo

import requests
from PIL import Image, ImageDraw, ImageFont

ZONE = ZoneInfo('Europe/Istanbul')
HOURS = (8, 12, 16, 20)
created_at = os.environ.get('RUN_CREATED_AT')
now = dt.datetime.fromisoformat(created_at.replace('Z', '+00:00')).astimezone(ZONE) if created_at else dt.datetime.now(ZONE)
schedule = os.environ.get('SCHEDULE')
if schedule:
    hour = {f'0 {h - 3} * * *': h for h in HOURS}[schedule]
else:
    hour = max((h for h in HOURS if h <= now.hour), default=20)
DAY = now.date() - dt.timedelta(days=int(now.hour < hour))

KEY = 'turkish_shaban'
API = 'https://quranenc.com/api/v1'
VERSES = [(94, 5), (2, 152), (53, 39), (20, 114), (93, 11), (55, 60), (49, 10), (16, 128), (17, 53), (40, 60), (2, 153), (21, 107), (39, 53), (30, 21), (42, 43), (7, 199), (3, 134), (65, 3), (29, 69), (16, 90), (24, 22), (31, 18), (17, 37), (13, 28), (2, 186), (11, 115), (3, 159), (7, 56), (49, 13), (57, 18), (4, 36)]


def source(day, slot_hour):
    chapter, verse = VERSES[((day - dt.date(2026, 12, 1)).days * len(HOURS) + HOURS.index(slot_hour) + 1) % len(VERSES)]
    def get(path):
        response = requests.get(API + path, timeout=45)
        response.raise_for_status()
        return response.json()
    editions = get('/translations/list/tr')['translations']
    version = next(x['version'] for x in editions if x['key'] == KEY)
    row = get(f'/translation/aya/{KEY}/{chapter}/{verse}')['result']
    assert (int(row['sura']), int(row['aya'])) == (chapter, verse)
    arabic, meal = row['arabic_text'].strip(), row['translation'].strip()
    assert arabic and meal and version
    link = f'https://quranenc.com/tr/browse/{KEY}/{chapter}#{verse}'
    reference = f'{chapter}. sûre · {verse}. ayet'
    credit = f'Şaban Piriş meali · QuranEnc.com · v{version}'
    note = (row.get('footnotes') or '').strip()
    caption = '\n\n'.join(filter(None, [reference, arabic, meal, note, credit, link]))
    return caption


def card(root, arabic, meal, reference, credit):
    image = Image.new('RGB', (1080, 1080), '#153C37')
    draw = ImageDraw.Draw(image)
    gold, cream = '#DAC697', '#FFF7E9'
    fonts = Path('/usr/share/fonts/truetype')
    sans = fonts / 'dejavu/DejaVuSans.ttf'
    serif = fonts / 'dejavu/DejaVuSerif.ttf'
    naskh = fonts / 'noto/NotoNaskhArabic-Regular.ttf'

    def centered_block(text, family, max_size, top, bottom, direction, language):
        for size in range(max_size, 19, -2):
            face = ImageFont.truetype(str(family), size, layout_engine=ImageFont.Layout.RAQM)
            options = {'font': face, 'direction': direction, 'language': language}
            lines = ['']
            for word in text.split():
                candidate = (lines[-1] + ' ' + word).strip()
                if lines[-1] and draw.textlength(candidate, **options) > 900:
                    lines.append(word)
                else:
                    lines[-1] = candidate
            boxes = [draw.textbbox((0, 0), line, **options) for line in lines]
            gap = max(10, size // 4)
            height = sum(box[3] - box[1] for box in boxes) + gap * (len(lines) - 1)
            if height <= bottom - top and all(box[2] - box[0] <= 900 for box in boxes):
                y = top + (bottom - top - height) / 2
                for line, (left, upper, right, lower) in zip(lines, boxes):
                    x = (1080 - (right - left)) / 2 - left
                    draw.text((x, y - upper), line, fill=cream, **options)
                    y += lower - upper + gap
                return
        raise ValueError('Ayet veya meal görsele sığmıyor')

    draw.rectangle((48, 48, 1032, 1032), outline=gold, width=2)
    draw.text((540, 134), 'AYET VAKTİ', font=ImageFont.truetype(str(sans), 32), fill=gold, anchor='mm')
    draw.text((540, 228), reference, font=ImageFont.truetype(str(sans), 36), fill=cream, anchor='mm')
    centered_block(arabic, naskh, 98, 295, 555, 'rtl', 'ar')
    draw.line((410, 586, 670, 586), fill=gold, width=2)
    centered_block(meal, serif, 57, 630, 887, 'ltr', 'tr')
    draw.text((540, 956), credit, font=ImageFont.truetype(str(sans), 24), fill=gold, anchor='mm')
    image.save(root / 'ayet.jpg', quality=95)


def checkpoint(root, message):
    subprocess.run(['git','add',str(root)],check=True)
    if subprocess.run(['git','diff','--cached','--quiet']).returncode:
        subprocess.run(['git','commit','-m',message],check=True)
    subprocess.run(['git','push','origin','HEAD:main'],check=True)


def call(url, token=None, data=None, params=None):
    headers = {'Authorization':'Bearer '+token} if token else {}
    response = requests.request('POST' if data is not None else 'GET', url, headers=headers, data=data, params=params, timeout=60)
    if not response.ok:
        details = response.json().get('error', {}) if 'json' in response.headers.get('Content-Type','') else {}
        if not isinstance(details, dict):
            details = {}
        code = details.get('code')
        subcode = details.get('error_subcode')
        print(f'Platform HTTP {response.status_code}, kod={code}, alt kod={subcode}')
        raise RuntimeError('Platform isteği reddetti')
    return response.json()


def publish(platform, url, caption, scheduled_at=None):
    env = os.environ
    if platform == 'telegram':
        result = call('https://api.telegram.org/bot'+env['TG_TOKEN']+'/sendPhoto', data={'chat_id':env['TG_CHANNEL'],'photo':url,'caption':caption})
        return result['result']['message_id']
    graph = 'https://graph.facebook.com/v24.0/'
    if platform == 'facebook':
        payload = {'url': url, 'caption': caption}
        if scheduled_at is not None:
            payload.update(published='false', scheduled_publish_time=int(scheduled_at.timestamp()), unpublished_content_type='SCHEDULED')
        return call(graph+env['FB_PAGE']+'/photos', env['FB_TOKEN'], payload)['id']
    threads = platform == 'threads'
    base = 'https://graph.threads.net/v1.0/' if threads else graph
    user, token = (env['TH_USER'],env['TH_TOKEN']) if threads else (env['IG_USER'],env['FB_TOKEN'])
    if threads and len(caption)>500:
        parts=caption.split('\n\n')
        caption='\n\n'.join([parts[0],parts[-2],parts[-1]])
    payload = {'media_type':'IMAGE','image_url':url,'text':caption} if threads else {'image_url':url,'caption':caption}
    container = call(base+user+('/threads' if threads else '/media'),token,payload)['id']
    field = 'status' if threads else 'status_code'
    for _ in range(15):
        status=call(base+container,token,params={'fields':field})[field]
        if status=='FINISHED':
            return call(base+user+('/threads_publish' if threads else '/media_publish'),token,{'creation_id':container})['id']
        if status in ('ERROR','EXPIRED'):
            break
        time.sleep(5)
    raise RuntimeError('Görsel işlenemedi')


def process_slot(day, slot_hour, scheduled_at=None):
    root = Path('gunluk') / day.isoformat() / f'{slot_hour:02d}00'
    if scheduled_at and (root / 'facebook.json').exists():
        state = json.loads((root / 'facebook.json').read_text())['state']
        if state == 'pending':
            env = os.environ
            posts = call('https://graph.facebook.com/v24.0/'+env['FB_PAGE']+'/scheduled_posts', env['FB_TOKEN'], params={'fields':'id,scheduled_publish_time,message','limit':100})
            caption = (root / 'metin.txt').read_text(encoding='utf-8')
            for post in posts['data']:
                if int(post['scheduled_publish_time']) == int(scheduled_at.timestamp()) and post.get('message','').strip() == caption.strip():
                    record = {'state':'scheduled', 'id':post['id'], 'scheduled_at':scheduled_at.isoformat()}
                    (root / 'facebook.json').write_text(json.dumps(record))
                    checkpoint(root, 'Facebook planlama kaydı doğrulandı')
                    return True
        return state in ('scheduled', 'published')
    root.mkdir(parents=True,exist_ok=True)
    textfile=root/'metin.txt'
    if not textfile.exists():
        textfile.write_text(source(day, slot_hour), encoding='utf-8')
    caption = textfile.read_text(encoding='utf-8')
    reference, arabic, meal, *_, credit, link = caption.split('\n\n')
    card(root, arabic, meal, reference, credit)
    checkpoint(root, 'Ayet görseli · '+str(root))
    if os.environ.get('LIVE')!='true':
        return True
    sha=subprocess.check_output(['git','rev-parse','HEAD'],text=True).strip()
    url=f"https://raw.githubusercontent.com/{os.environ['GITHUB_REPOSITORY']}/{sha}/{root}/ayet.jpg"
    ready={'telegram':['TG_TOKEN','TG_CHANNEL'],'facebook':['FB_TOKEN','FB_PAGE'],'instagram':['FB_TOKEN','IG_USER'],'threads':['TH_TOKEN','TH_USER']}
    failed=[]
    for name, keys in ready.items():
        if scheduled_at and name != 'facebook':
            continue
        receipt=root/(name+'.json')
        if receipt.exists():
            if json.loads(receipt.read_text())['state'] not in ('published', 'scheduled'):
                failed.append(name)
            continue
        if not all(os.environ.get(k) for k in keys):
            print(name,'bağlantısı bekleniyor')
            if name == 'facebook':
                failed.append(name)
            continue
        receipt.write_text(json.dumps({'state':'pending'}))
        checkpoint(root, name+' · gönderim başladı')
        try:
            post_id=publish(name,url,caption,scheduled_at)
        except Exception as error:
            print(name,type(error).__name__,'· gönderim kontrol edilmeli')
            failed.append(name)
            continue
        result = {'state': 'published', 'id': str(post_id)}
        if scheduled_at:
            result.update(state='scheduled', scheduled_at=scheduled_at.isoformat())
        receipt.write_text(json.dumps(result))
        checkpoint(root, name+' · '+result['state'])
    return not failed


def main():
    if os.environ.get('FB_TOKEN') and os.environ.get('FB_PAGE'):
        page = call('https://graph.facebook.com/v24.0/me', os.environ['FB_TOKEN'], params={'fields':'id'})
        if page.get('id') != os.environ['FB_PAGE']:
            sys.exit('Facebook anahtarı, yapılandırılmış sayfaya ait değil')
    success = process_slot(DAY, hour)
    if os.environ.get('LIVE') == 'true':
        current = dt.datetime.now(ZONE)
        for day in (current.date(), current.date() + dt.timedelta(days=1)):
            for slot_hour in HOURS:
                target = dt.datetime.combine(day, dt.time(slot_hour), tzinfo=ZONE)
                if dt.timedelta(minutes=20) <= target - current <= dt.timedelta(days=1):
                    if not process_slot(day, slot_hour, target):
                        success = False
    if not success:
        sys.exit('Gönderim kayıtlarını kontrol edin')


if __name__=='__main__':
    main()
