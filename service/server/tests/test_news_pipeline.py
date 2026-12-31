import json
import requests
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import database
import news_pipeline
import scanner_engine


UTC = timezone.utc


class NewsPipelineIntegrationTests(unittest.TestCase):
    def test_material_event_public_dispatch(self):
        from news_publication_gate import FLAG
        from news_quality import PUBLIC_EDITORIAL_VERSION
        env = {'AI_TRADER_OPERATION_MODE':'news_only', 'NEWS_EVENTS_RUNTIME':'false',
               'STOCK_SCANNER_PUBLIC_TRANSLATION_ONLY_ENABLED':'true',
               'STOCK_SCANNER_PUBLIC_NEWS_STRICT_QUALITY_ENABLED':'false',
               'TELEGRAM_NEWS_HOURLY_DIGEST_ENABLED':'true', 'TELEGRAM_NEWS_YAHOO_DIGEST_ONLY_ENABLED':'true',
               'TELEGRAM_CHAT_ID':'-100123', 'TELEGRAM_MARKET_NEWS_THREAD_ID':'21', FLAG:'true',
               'TELEGRAM_NEWS_SINGLE_POSTS_ENABLED':'true', 'TELEGRAM_STOCK_IMPACT_LABELS_ENABLED':'true',
               'SEC_INTELLIGENCE_MODE':'paper', 'SEC_INTELLIGENCE_KILL_SWITCH':'false',
               'STOCK_SCANNER_TELEGRAM_ENABLED':'true', 'TELEGRAM_BUYBACK_ACTIVITY_THREAD_ID':'42',
               'SEC_ACTIVITY_TOPICS_NOT_BEFORE':news_pipeline._z(self.clock-timedelta(hours=1))}
        court = 'Court Rejects Meta’s Attempt to Dismiss Consumer Fraud Case'
        events = [
            ('ASML', 'ASML reports transactions and completion of its current share buyback program',
             'חברת ASML דיווחה על סיום התוכנית לרכישה חוזרת של מניות'),
            ('COF','Capital One to buy Cars.com for $993M','קפיטל וואן תרכוש את Cars.com תמורת 993 מיליון דולר'),
            ('COF','Capital One to acquire Cars.com','קפיטל וואן תרכוש את Cars.com'),
            ('COF','Capital One to acquire Cars.com for $17 a share','קפיטל וואן תרכוש את Cars.com תמורת 17 דולר למניה'),
            ('ASML','Wall Street Just Cut ASML’s Target But I’m Buying at $1,400','אני קונה את מניית ASML'),
            ('META', court, 'בית המשפט דחה את בקשת מטא לסילוק תביעת הונאה צרכנית'),
            ('RTX', 'RTX Awarded $692.4 Million Army Contract Modification',
             'RTX זכתה בתיקון חוזה של הצבא בשווי 692.4 מיליון דולר'),
            ('INCY', 'Incyte Reports Mixed Phase 3 Trial Results for Opzelura in Hidradenitis Suppurativa',
             'אינצייט מדווחת על תוצאות מעורבות בניסוי שלב 3 עבור אופזלורה'),
            ('TMO', 'Reduced Serum Cell Culture Media Market Forecast to Grow from $378.07 Million (2026) to $585.90 Million by 2032, Profiling Thermo Fisher Scientific, Lonza, Sartorius & Other Key Players',
             'תחזית שוק מדיה לתרבית תאי סירום מצומצמת צפויה לצמוח מ-378.07 מיליון דולר (2026) ל-585.90 מיליון דולר עד שנת 2032, עם ניתוח של Thermo Fisher Scientific, Lonza, Sartorius ושחקנים מרכזיים אחרים'),
        ]
        with (patch.dict(os.environ, env), patch('stock_scanner.send_telegram', return_value='sent') as send,
              patch.object(scanner_engine, 'now_z', return_value=news_pipeline._z(self.clock)),
              patch.object(scanner_engine, 'datetime', wraps=datetime) as clock,
              patch('stock_scanner.settings', return_value={'telegram_enabled':True})):
            clock.now.return_value = self.clock
            names = {'INCY': 'Incyte', 'TMO': 'Thermo Fisher Scientific'}
            resolver = patch.object(news_pipeline, '_company_for_ticker', side_effect=lambda cur, t: names.get(t, t))
            resolver.start()
            self.addCleanup(resolver.stop)
            for i, (symbol, title, translated) in enumerate(events):
                article = dict(self.item('yahoo_priority', f'https://finance.yahoo.com/news/event-{i}.html', symbol),
                               title=title, source_excerpt='')
                news_pipeline.ingest_items([article], self.clock)
                news_pipeline.analyze_news_jobs(analyzer=lambda rows: [
                    dict(id=n['id'], title_he=translated, summary_he='', interpretation_he='',
                         _impact_review={'META':'negative|' + title, 'RTX':'positive|' + title,
                                         'INCY':'mixed|' + title}.get(symbol, ''),
                         related=True, quality_version=PUBLIC_EDITORIAL_VERSION, sentiment=None) for n in rows],
                    at=self.clock)
                scanner_engine.process_telegram_outbox()
            self.assertEqual([c.args[2] for c in send.call_args_list],
                             ['buyback_activity'] + ['market_news'] * 6)
            self.assertIn('🟢 השפעה חיובית', send.call_args_list[4].args[0])
            self.assertIn('⚪ השפעה מעורבת', send.call_args_list[5].args[0])
            self.assertNotIn('TMO', send.call_args_list[6].args[0])
            self.assertNotIn('השפעה', send.call_args_list[6].args[0])
            self.assertIn('🔴 השפעה שלילית', send.call_args_list[3].args[0])
            self.assertIn('השלמת תוכנית הרכישה העצמית', send.call_args_list[0].args[0])
            self.assertIn('993', send.call_args_list[1].args[0])
            self.assertIn('17', send.call_args_list[2].args[0])


    def test_target_commentary_first(self):
        self._target_dispatch(False)

    def test_target_note_first(self):
        self._target_dispatch(True)

    def test_target_overlapping_claims(self):
        self._target_dispatch(False, concurrent=True)

    def test_target_rate_limit(self):
        self._target_dispatch(False, retry=True)

    def test_target_terminal_failure(self):
        self._target_dispatch(False, terminal=True)

    def _target_dispatch(self, reverse, concurrent=False, retry=False, terminal=False):
        from test_editorial_context_pairs import RECAP, NOTE
        from news_publication_gate import FLAG
        from news_quality import PUBLIC_EDITORIAL_VERSION
        pair = [
            (RECAP, 'מניית COIN בירידה חודשית כאשר BTIG מורידה את מחיר היעד של Coinbase', 'Stocktwits', 0),
            (NOTE, 'BTIG הוריד את מחיר היעד של Coinbase Global מ־$240 ל־$170', 'MT Newswires', 76)]
        translations = {item[0]: item[1] for item in pair}
        items = [dict(self.item('yahoo_priority', f'https://finance.yahoo.com/news/offer-{age}.html', 'COIN'),
                      title=title, publisher=publisher, source_excerpt='',
                      published_at=(self.clock-timedelta(minutes=age)).isoformat())
                 for title, _, publisher, age in pair[::(-1 if reverse else 1)]]
        env = {'TELEGRAM_ANALYST_UPDATES_THREAD_ID':'37', 'TELEGRAM_ANALYST_UPDATES_TOPIC_ENABLED':'true', 'AI_TRADER_OPERATION_MODE':'news_only', 'NEWS_EVENTS_RUNTIME':'false',
               'STOCK_SCANNER_PUBLIC_TRANSLATION_ONLY_ENABLED':'true',
               'STOCK_SCANNER_PUBLIC_NEWS_STRICT_QUALITY_ENABLED':'false',
               'TELEGRAM_NEWS_HOURLY_DIGEST_ENABLED':'true', 'TELEGRAM_NEWS_YAHOO_DIGEST_ONLY_ENABLED':'true',
               'TELEGRAM_CHAT_ID':'-100123', 'TELEGRAM_MARKET_NEWS_THREAD_ID':'21', FLAG:'true',
               'TELEGRAM_NEWS_SINGLE_POSTS_ENABLED':'true', 'TELEGRAM_STOCK_IMPACT_LABELS_ENABLED':'true'}
        with (patch.object(news_pipeline, '_company_for_ticker', return_value='Coinbase Global'),
              patch.dict(os.environ, env), patch('stock_scanner.send_telegram', return_value='sent') as send,
              patch.object(scanner_engine, 'now_z', return_value=news_pipeline._z(self.clock)),
              patch.object(scanner_engine, 'datetime', wraps=datetime) as clock,
              patch('stock_scanner.settings', return_value={'telegram_enabled':True})):
            clock.now.return_value = self.clock
            news_pipeline.ingest_items(items, self.clock)
            def translate(rows):
                return [dict(id=row['id'], title_he=translations[row['title']], related=True,
                             summary_he='', interpretation_he='', quality_version=PUBLIC_EDITORIAL_VERSION,
                             sentiment=None) for row in rows]
            if retry or terminal:
                send.side_effect = [json.dumps({'http_status':429, 'retry_after':30, 'terminal':terminal}), 'sent', 'sent']
            for _ in pair:
                news_pipeline.analyze_news_jobs(analyzer=translate, at=self.clock, limit=1)
                if not concurrent:
                    scanner_engine.process_telegram_outbox()
            if terminal:
                self.assertEqual(send.call_count, 2)
                self.assertIn('חודשית', send.call_args.args[0])
                return
            if retry:
                self.assertEqual(send.call_count, 1)
                clock.now.return_value = self.clock + timedelta(seconds=31)
                scanner_engine.now_z.return_value = news_pipeline._z(clock.now.return_value)
                scanner_engine.process_telegram_outbox()
                self.assertEqual(send.call_count, 2)
                self.assertIn('170', send.call_args.args[0])
                self.assertFalse(self.rows("SELECT id FROM scanner_telegram_outbox WHERE status IN ('news_digest_pending','news_digest_sending')"))
                return
            if concurrent:
                from news_hourly_digest import deliver, PENDING
                note, recap = scanner_engine._claim_telegram_outbox()
                cfg = {'telegram_enabled': True}
                self.assertEqual(deliver(recap, cfg, self.clock, send), PENDING)
                send.assert_not_called()
                self.assertEqual(deliver(note, cfg, self.clock, send), 'sent')
                scanner_engine.process_telegram_outbox()
            self.assertEqual(send.call_count, 1, self.rows('SELECT status,last_error FROM scanner_news_jobs'))
            self.assertIn('170', send.call_args.args[0])
            self.assertIn('240', send.call_args.args[0])
            self.assertEqual(send.call_args.args[2], 'analyst_update')
            self.assertFalse(self.rows("SELECT id FROM scanner_telegram_outbox WHERE status IN ('news_digest_pending','news_digest_sending')"))

    def test_joint_bid_first(self):
        self._bid_dispatch(False)

    def test_partial_bid_first(self):
        self._bid_dispatch(True)

    def _bid_dispatch(self, reverse):
        from news_publication_gate import FLAG
        from news_quality import PUBLIC_EDITORIAL_VERSION
        from telegram_topics import thread_id_for_event
        pair = [
            ('Altria and Japan Tobacco raise Imperial Brands bid before Christmas deadline',
             'אלטריה וג׳פן טאבקו מעלות את הצעת הרכישה עבור אימפריאל ברנדס לפני חג המולד', 'Euronews', 0),
            ('Altria Raises Imperial Brands Takeover Bid to Around $49.14 a Share',
             'אלטריה מעלה את הצעת ההשתלטות על אימפריאל ברנדס לכ-49.14 דולר למניה', 'MT Newswires', 59)]
        translations = {item[0]: item[1] for item in pair}
        items = [dict(self.item('yahoo_priority', f'https://finance.yahoo.com/news/offer-{age}.html', 'MO'),
                      title=title, publisher=publisher, source_excerpt='',
                      published_at=(self.clock-timedelta(minutes=age)).isoformat())
                 for title, _, publisher, age in pair[::(-1 if reverse else 1)]]
        env = {'AI_TRADER_OPERATION_MODE':'news_only', 'NEWS_EVENTS_RUNTIME':'false',
               'STOCK_SCANNER_PUBLIC_TRANSLATION_ONLY_ENABLED':'true',
               'STOCK_SCANNER_PUBLIC_NEWS_STRICT_QUALITY_ENABLED':'false',
               'TELEGRAM_NEWS_HOURLY_DIGEST_ENABLED':'true', 'TELEGRAM_NEWS_YAHOO_DIGEST_ONLY_ENABLED':'true',
               'TELEGRAM_CHAT_ID':'-100123', 'TELEGRAM_MARKET_NEWS_THREAD_ID':'21', FLAG:'true',
               'TELEGRAM_NEWS_SINGLE_POSTS_ENABLED':'true', 'TELEGRAM_STOCK_IMPACT_LABELS_ENABLED':'true'}
        with (patch.object(news_pipeline, '_company_for_ticker', return_value='Altria Group'),
              patch.dict(os.environ, env), patch('stock_scanner.send_telegram', return_value='sent') as send,
              patch.object(scanner_engine, 'now_z', return_value=news_pipeline._z(self.clock)),
              patch.object(scanner_engine, 'datetime', wraps=datetime) as clock,
              patch('stock_scanner.settings', return_value={'telegram_enabled':True})):
            clock.now.return_value = self.clock
            news_pipeline.ingest_items(items, self.clock)
            def translate(rows):
                return [dict(id=row['id'], title_he=translations[row['title']], related=True,
                             summary_he='', interpretation_he='', quality_version=PUBLIC_EDITORIAL_VERSION,
                             sentiment=None) for row in rows]
            for _ in pair:
                news_pipeline.analyze_news_jobs(analyzer=translate, at=self.clock, limit=1)
                scanner_engine.process_telegram_outbox()
            self.assertEqual(send.call_count, 1, self.rows('SELECT status,last_error FROM scanner_news_jobs'))
            text = send.call_args.args[0]
            self.assertEqual(thread_id_for_event(send.call_args.args[2]), 21)
            self.assertIn('MO', text)
            self.assertIn(pair[0][1], text)
            self.assertNotIn('49.14', text)
            self.assertNotIn('דולר', text)


    def test_publication_gate_dispatches_by_evidence_with_mock_telegram(self):
        self._check_publication_gate_dispatch(single=False)

    def test_publication_gate_sends_accepted_stories_individually(self):
        self._check_publication_gate_dispatch(single=True)

    def test_single_stock_digest_post_shows_the_retained_direction(self):
        self._check_publication_gate_dispatch(single=True, stock_impact=True)

    def test_source_impact_without_editorial_sentiment(self):
        self._check_publication_gate_dispatch(single=True, stock_impact=True, source_only='positive')

    def test_batch_source_impact_without_editorial_sentiment(self):
        self._check_publication_gate_dispatch(single=False, stock_impact=True, source_only='positive')

    def test_reviewed_impact_single(self):
        self._check_publication_gate_dispatch(single=True, stock_impact=True, source_only='review')

    def test_reviewed_impact_batch(self):
        self._check_publication_gate_dispatch(single=False, stock_impact=True, source_only='review')

    def test_negative_source_single(self):
        self._check_publication_gate_dispatch(single=True, stock_impact=True, source_only='negative')

    def test_negative_source_batch(self):
        self._check_publication_gate_dispatch(single=False, stock_impact=True, source_only='negative')

    def _check_publication_gate_dispatch(self, *, single, stock_impact=False, source_only=None):
        label = '🔴 השפעה שלילית' if source_only == 'negative' else '🟢 השפעה חיובית'

        from news_hourly_digest import closed_hour, GATE_IDENTITY_PREFIX
        from news_publication_gate import FLAG
        from news_quality import PUBLIC_EDITORIAL_VERSION
        from telegram_topics import thread_id_for_event

        env = {
            'AI_TRADER_OPERATION_MODE': 'news_only', 'NEWS_EVENTS_RUNTIME': 'false',
            'STOCK_SCANNER_PUBLIC_TRANSLATION_ONLY_ENABLED': 'true',
            'STOCK_SCANNER_PUBLIC_NEWS_STRICT_QUALITY_ENABLED': 'false',
            'TELEGRAM_NEWS_HOURLY_DIGEST_ENABLED': 'true', 'TELEGRAM_NEWS_YAHOO_DIGEST_ONLY_ENABLED': 'true',
            'TELEGRAM_CHAT_ID': '-100123', 'TELEGRAM_MARKET_NEWS_THREAD_ID': '21',
            'TELEGRAM_PERSONAL_NEWS_THREAD_ID': '41', FLAG: 'true',
            'TELEGRAM_NEWS_SINGLE_POSTS_ENABLED': 'true' if single else 'false',
            'TELEGRAM_STOCK_IMPACT_LABELS_ENABLED': 'true' if stock_impact else 'false',
        }

        def submit(index, title, title_he, *, provider='telegram_channels', ticker=None, at=None):
            hint = ''
            if source_only == 'review' and ticker:
                title = 'Micron secures a multi-year supply contract with a major chip customer $MU|FJ'
                hint = 'positive|' + title.split(' ', 1)[1]
                title_he = 'מיקרון השיגה חוזה אספקה רב שנתי עם לקוח שבבים גדול'
            elif source_only == 'negative' and ticker:
                title = 'Micron cuts revenue guidance for next fiscal year following new export controls $MU|FJ'
                title_he = 'מיקרון הפחיתה את תחזית ההכנסות לשנה הבאה בעקבות מגבלות יצוא חדשות'
            elif source_only and ticker:
                title = 'Micron wins a multi-year supply contract with a major chip customer $MU|FJ'
                title_he = 'מיקרון זכתה בחוזה אספקה רב שנתי עם לקוח שבבים גדול'
            current = at or self.clock
            url = (f'https://finance.yahoo.com/news/gate-{index}.html' if provider == 'yahoo_priority'
                   else f'https://t.me/financialjuice/{500+index}')
            article = dict(self.item(provider, url, ticker), title=title, source_excerpt='',
                           published_at=current.isoformat())
            news_pipeline.ingest_items([article], current)
            return news_pipeline.analyze_news_jobs(analyzer=lambda rows: [
                dict(id=row['id'], title_he=title_he, summary_he='', interpretation_he='',
                     quality_version=PUBLIC_EDITORIAL_VERSION, related=True,
                     _impact_review=hint, sentiment=None if source_only else 'positive', _public_translation_only=ticker is None) for row in rows], at=current)

        def dispatch(at):
            with (patch.object(scanner_engine,'now_z',return_value=news_pipeline._z(at)),
                  patch.object(scanner_engine,'datetime',wraps=datetime) as clock,
                  patch('stock_scanner.settings',return_value={'telegram_enabled':True})):
                clock.now.return_value = at
                return scanner_engine.process_telegram_outbox()

        if source_only:
            # Exercise both digest formats for a material story normally sent directly.
            from news_publication_gate import publication_decision
            def digest_watch(*args, **kwargs):
                verdict = publication_decision(*args, **kwargs)
                if verdict and verdict.reason == 'watchlist_material_event':
                    return verdict._replace(disposition='digest')
                return verdict
            override = patch('news_publication_gate.publication_decision', digest_watch)
            override.start()
            self.addCleanup(override.stop)

        with (patch.dict(os.environ,env),
              patch.object(scanner_engine,'now_z',return_value=news_pipeline._z(self.clock)),
              patch('stock_scanner.send_telegram',return_value='sent') as send):
            scanner_engine.set_news_watchlist('MU','Micron Technology')
            self.assertEqual(submit(1,'USTR proposes new 15% tariffs on European imports',
                                    'נציג הסחר האמריקאי מציע מכס של 15% על יבוא מאירופה')['alerts'],1)
            self.assertEqual(submit(2,'Synthetic Secures $118 Million Credit Facility From Example',
                                    'סינתטיק השיגה מסגרת אשראי של 118 מיליון דולר')['alerts'],1)
            self.assertEqual(submit(3,'US MBA MORTGAGE APPLICATIONS ACTUAL -3.6% (FORECAST -, PREVIOUS 6.1%)',
                                    'בקשות למשכנתאות בארה״ב ירדו ב־3.6%, לעומת עלייה של 6.1% קודם')['alerts'],1)
            self.assertEqual(submit(4,'Synthetic, Example Under Investigation Over Possible Misuse of Data, Florida AG Says',
                                    'לפי התובע הכללי בפלורידה נפתחה חקירה בנושא שימוש בנתונים',
                                    provider='yahoo_priority')['alerts'],1)
            self.assertEqual(submit(5,'Micron CFO: New export controls have not changed its growth forecast for next fiscal year, '
                                    'with demand still exceeding supply $MU|FJ',
                                    'מיקרון שמרה על התחזית והביקוש עדיין גבוה מההיצע',ticker='MU')['alerts'],1)
            self.assertEqual(submit(6,'Synthetic and Example discuss market trends',
                                    'סינתטיק ודוגמה דנו במגמות השוק')['alerts'],0)
            self.assertEqual(submit(7,'Stocks to Watch: Synthetic, Example, Third Corp',
                                    'רשימת מניות למעקב היום')['alerts'],0)
            topics = self.rows("SELECT message FROM scanner_telegram_outbox WHERE event_type='news_digest'")
            self.assertEqual({json.loads(r['message'])['destination'] for r in topics},
                             {'market_news','watchlist_news'})
            self.assertTrue(all(json.loads(r['message'])['identity'].startswith(GATE_IDENTITY_PREFIX) for r in topics))
            if single:
                self.assertEqual(len(topics), 4)
                self.assertTrue(all(json.loads(item['message'])['single_post'] for item in topics))
                self.assertEqual(dispatch(self.clock), {'sent': 5, 'failed': 0})
                self.assertTrue(all('סיכום חדשות שעתי' not in c.args[0] for c in send.call_args_list))
                self.assertEqual(sum(thread_id_for_event(c.args[2]) == 41 for c in send.call_args_list), 1)
                if stock_impact:
                    watch = next(c.args[0] for c in send.call_args_list if thread_id_for_event(c.args[2]) == 41)
                    self.assertIn(label, watch)
                    self.assertTrue(all('השפעה' not in c.args[0] for c in send.call_args_list
                                        if thread_id_for_event(c.args[2]) != 41))
                self.assertEqual(sum('חקירה' in c.args[0] for c in send.call_args_list), 1)
                self.assertEqual(dispatch(self.clock), {'sent': 0, 'failed': 0})
                return
            self.assertEqual(dispatch(self.clock),{'sent':1,'failed':0},
                             self.rows('SELECT event_type,status,last_error,next_attempt_at FROM scanner_telegram_outbox'))
            self.assertEqual(thread_id_for_event(send.call_args.args[2]),21)
            self.assertIn('מציע מכס',send.call_args.args[0])
            close = closed_hour(self.clock)
            self.assertEqual(dispatch(close),{'sent':2,'failed':0})
            market,watch = send.call_args_list[1:]
            self.assertEqual([thread_id_for_event(x.args[2]) for x in (market,watch)],[21,41])
            self.assertIn('חקירה',market.args[0])
            self.assertIn('\n\n• ',market.args[0])
            self.assertEqual(market.args[0].count('• '),3)
            self.assertEqual(watch.args[0].count('• '),1)
            self.assertIn('MU · מיקרון',watch.args[0])
            if source_only:
                self.assertIn(label, watch.args[0])
            self.assertEqual(dispatch(close),{'sent':0,'failed':0})
            self.assertEqual(send.call_count,3)
            self.assertTrue(any((row['last_error'] or '').startswith('publication_gate_review:')
                                for row in self.rows('SELECT last_error FROM scanner_news_jobs')))

    def test_publication_gate_defaults_off_and_never_falls_back_when_hourly_send_is_unavailable(self):
        from news_hourly_digest import queue_or_send
        from news_publication_gate import FLAG

        env = {'AI_TRADER_OPERATION_MODE':'news_only','NEWS_EVENTS_RUNTIME':'false',
               'STOCK_SCANNER_PUBLIC_TRANSLATION_ONLY_ENABLED':'true','STOCK_SCANNER_PUBLIC_NEWS_STRICT_QUALITY_ENABLED':'false',
               'TELEGRAM_NEWS_HOURLY_DIGEST_ENABLED':'false','TELEGRAM_NEWS_YAHOO_DIGEST_ONLY_ENABLED':'false'}
        title_he = 'סינתטיק השיגה מסגרת אשראי של 118 מיליון דולר'
        row = dict(id=1,published_at=news_pipeline._z(self.clock),provider='telegram_channels',
                   title='Synthetic Secures $118 Million Credit Facility From Example')
        with patch.dict(os.environ,env), database.get_db_connection() as conn:
            os.environ.pop(FLAG,None)
            self.assertTrue(queue_or_send(conn.cursor(),row,'market-news:1:v1','market_news',title_he,self.clock,
                                          title=title_he))
            with patch.dict(os.environ,{FLAG:'true'}):
                self.assertFalse(queue_or_send(conn.cursor(),{**row,'id':2},'market-news:2:v1','market_news',
                                               title_he,self.clock,title=title_he))
        self.assertEqual(self.rows('SELECT dedupe_key FROM scanner_telegram_outbox'),[{'dedupe_key':'market-news:1:v1'}])

    def test_publication_gate_retains_new_facts_from_the_same_source_and_stops_pending_on_disable(self):
        from news_hourly_digest import closed_hour, deliver
        from news_publication_gate import FLAG
        from news_quality import PUBLIC_EDITORIAL_VERSION

        env = {'AI_TRADER_OPERATION_MODE':'news_only','NEWS_EVENTS_RUNTIME':'false',
               'STOCK_SCANNER_PUBLIC_TRANSLATION_ONLY_ENABLED':'true','STOCK_SCANNER_PUBLIC_NEWS_STRICT_QUALITY_ENABLED':'false',
               'TELEGRAM_NEWS_HOURLY_DIGEST_ENABLED':'true','TELEGRAM_NEWS_YAHOO_DIGEST_ONLY_ENABLED':'false',
               'TELEGRAM_CHAT_ID':'-100123','TELEGRAM_MARKET_NEWS_THREAD_ID':'21',FLAG:'true'}
        url = 'https://t.me/financialjuice/970'
        article = dict(self.item('telegram_channels',url),source_excerpt='')

        def submit(amount,at):
            story = dict(article,title=f'Synthetic Secures ${amount} Million Credit Facility From Example')
            news_pipeline.ingest_items([story],at)
            return news_pipeline.analyze_news_jobs(analyzer=lambda rows: [
                dict(id=row['id'],title_he=f'סינתטיק השיגה מסגרת אשראי של {amount} מיליון דולר',
                     summary_he='',interpretation_he='',quality_version=PUBLIC_EDITORIAL_VERSION,
                     related=True,_public_translation_only=True) for row in rows],at=at)

        def claim(at):
            with patch.object(scanner_engine,'now_z',return_value=news_pipeline._z(at)):
                (claimed,) = scanner_engine._claim_telegram_outbox()
            return claimed

        with patch.dict(os.environ,env), patch('stock_scanner.send_telegram',return_value='sent') as send:
            close = closed_hour(self.clock)
            with patch('news_publication_gate.VERSION', 'source-publication-v11'):
                self.assertEqual(submit(118,self.clock)['alerts'],1)
            self.assertEqual(deliver(claim(close),{'telegram_enabled':True},close,send),'sent')
            self.assertIn('118',send.call_args.args[0])
            self.assertEqual(submit(118,close)['alerts'],0)
            self.assertEqual(submit(160,close)['alerts'],1)
            second_close = closed_hour(close)
            self.assertEqual(deliver(claim(second_close),{'telegram_enabled':True},second_close,send),'sent')
            self.assertIn('160',send.call_args.args[0])
            self.assertEqual(submit(190,second_close)['alerts'],1)
            final_close = closed_hour(second_close)
            with patch.dict(os.environ,{FLAG:'false'}):
                self.assertEqual(deliver(claim(final_close),{'telegram_enabled':True},final_close,send),'cancelled')
            self.assertEqual(send.call_count,2)
            self.assertEqual(submit(190,final_close)['alerts'],0)

    def test_publication_gate_uses_confirmed_digest_receipt_across_sources_at_dispatch(self):
        from news_hourly_digest import closed_hour, queue_or_send
        from news_publication_gate import FLAG

        env = {'AI_TRADER_OPERATION_MODE':'news_only','NEWS_EVENTS_RUNTIME':'false',
               'STOCK_SCANNER_PUBLIC_TRANSLATION_ONLY_ENABLED':'true','STOCK_SCANNER_PUBLIC_NEWS_STRICT_QUALITY_ENABLED':'false',
               'TELEGRAM_NEWS_HOURLY_DIGEST_ENABLED':'true','TELEGRAM_NEWS_YAHOO_DIGEST_ONLY_ENABLED':'true',
               'TELEGRAM_CHAT_ID':'-100123','TELEGRAM_MARKET_NEWS_THREAD_ID':'21',FLAG:'true'}
        title = 'Federal Reserve cuts rates by 25 basis points'
        hebrew = 'הפדרל ריזרב הוריד את הריבית ב־25 נקודות בסיס'

        def queue(index,provider,excerpt,now):
            translated = hebrew if not excerpt else hebrew+' החל ממרץ'
            stamp = news_pipeline._z(now)
            with (database.get_db_connection() as conn,
                  patch.object(scanner_engine,'now_z',return_value=stamp)):
                cur = conn.cursor()
                cur.execute("""INSERT INTO scanner_news(fingerprint,scope,title,publisher,url,published_at,
                    fetched_at,provider,content_hash,source_facts_json,title_he,analysis_status)
                    VALUES(?,'market',?,'Syndicated',?,?,?,?,'v1',?,?,'public_translated')""",
                    (f'gate-syndication-{index}',title,f'https://example.test/archive-{index}',stamp,stamp,
                     provider,json.dumps({'source_excerpt':excerpt}),translated))
                story = dict(cur.execute('SELECT * FROM scanner_news WHERE id=?',(cur.lastrowid,)).fetchone())
                self.assertTrue(queue_or_send(cur,story,f"market-news:{story['id']}:v1",'market_news',
                                              translated,now,title=translated))

        def dispatch(at):
            with (patch.object(scanner_engine,'now_z',return_value=news_pipeline._z(at)),
                  patch.object(scanner_engine,'datetime',wraps=datetime) as clock,
                  patch('stock_scanner.settings',return_value={'telegram_enabled':True})):
                clock.now.return_value = at
                return scanner_engine.process_telegram_outbox()

        with patch.dict(os.environ,env), patch('stock_scanner.send_telegram',return_value='sent') as send:
            queue(1,'yahoo_priority','',self.clock)
            close = closed_hour(self.clock)
            self.assertEqual(dispatch(close),{'sent':1,'failed':0})
            queue(2,'telegram_channels','',close)
            self.assertEqual(dispatch(close),{'sent':0,'failed':0})
            self.assertEqual(self.rows("""SELECT last_error FROM scanner_telegram_outbox
                WHERE status='cancelled'"""),[{'last_error':'publication_gate_already_sent'}],
                self.rows('SELECT dedupe_key,status,next_attempt_at,last_error FROM scanner_telegram_outbox'))
            queue(3,'telegram_channels','The new rate takes effect on March 1.',close)
            self.assertEqual(dispatch(close),{'sent':1,'failed':0})
            self.assertIn('החל ממרץ',send.call_args.args[0])

    def test_publication_receipt_converges_direct_and_hourly_news_without_losing_updates(self):
        from news_hourly_digest import closed_hour, queue_or_send
        from news_publication_gate import FLAG

        env = {'AI_TRADER_OPERATION_MODE':'news_only','NEWS_EVENTS_RUNTIME':'false',
               'STOCK_SCANNER_PUBLIC_TRANSLATION_ONLY_ENABLED':'true','STOCK_SCANNER_PUBLIC_NEWS_STRICT_QUALITY_ENABLED':'false',
               'TELEGRAM_NEWS_HOURLY_DIGEST_ENABLED':'true','TELEGRAM_NEWS_YAHOO_DIGEST_ONLY_ENABLED':'true',
               'TELEGRAM_CHAT_ID':'-100123','TELEGRAM_MARKET_NEWS_THREAD_ID':'21',FLAG:'true'}
        original = 'Synthetic signs supply contract worth $340 million with Example'
        translated = 'סינתטיק חתמה על הסכם אספקה של 340 מיליון דולר עם אקסמפל'

        def queue(i, title, copy, at, provider='telegram_channels', excerpt=''):
            stamp = news_pipeline._z(at)
            with (database.get_db_connection() as conn, patch.object(scanner_engine,'now_z',return_value=stamp)):
                cur = conn.cursor()
                cur.execute("""INSERT INTO scanner_news(fingerprint,scope,title,publisher,url,published_at,
                    fetched_at,provider,content_hash,source_facts_json,title_he,analysis_status)
                    VALUES(?,'market',?,'Example',?,?,?,?,'v1',?,?,'public_translated')""",
                    (f'global-receipt-{i}',title,f'https://example.test/receipt-{i}',stamp,stamp,
                     provider,json.dumps({'source_excerpt':excerpt}),copy))
                source = dict(cur.execute('SELECT * FROM scanner_news WHERE id=?',(cur.lastrowid,)).fetchone())
                self.assertTrue(queue_or_send(cur,source,f"market-news:{source['id']}:v1",'market_news',copy,at,title=copy))

        def dispatch(at):
            with (patch.object(scanner_engine,'now_z',return_value=news_pipeline._z(at)),
                  patch.object(scanner_engine,'datetime',wraps=datetime) as clock,
                  patch('stock_scanner.settings',return_value={'telegram_enabled':True})):
                clock.now.return_value = at
                return scanner_engine.process_telegram_outbox()

        with patch.dict(os.environ,env), patch('stock_scanner.send_telegram',return_value='sent') as send:
            queue(1,original,translated,self.clock)
            self.assertEqual(dispatch(self.clock),{'sent':1,'failed':0})
            self.assertTrue(send.call_args.kwargs['require_receipt'])

            repeat = self.clock + timedelta(minutes=5)
            queue(2,'Breaking: '+original.replace('signs','signed')+'|FJ',
                  'אקסמפל וסינתטיק חתמו על הסכם אספקה בסך 340 מיליון דולר',repeat)
            self.assertEqual(dispatch(repeat),{'sent':0,'failed':0})

            queue(3,'Just in: '+original,translated,repeat,'yahoo_priority')
            close = closed_hour(repeat)
            self.assertEqual(dispatch(close),{'sent':0,'failed':0})

            queue(4,'Breaking: '+original,translated+' האחריות תוארך עד 2029',close,
                  excerpt='The parties also agreed to extend the warranty through 2029.')
            self.assertEqual(dispatch(close),{'sent':1,'failed':0})
            self.assertIn('2029',send.call_args.args[0])

            changed = close + timedelta(minutes=3)
            queue(5,'Synthetic signs separate supply contract worth $350 million with Example',
                  translated.replace('340','350'),changed,'yahoo_priority')
            self.assertEqual(dispatch(closed_hour(changed)),{'sent':1,'failed':0})
            queue(6,'Breaking: Synthetic signs separate supply contract worth $350 million with Example',
                  translated.replace('340','350'),closed_hour(changed)+timedelta(minutes=1))
            self.assertEqual(dispatch(closed_hour(changed)+timedelta(minutes=1)),{'sent':0,'failed':0})
            new_topic = closed_hour(changed)+timedelta(minutes=2)
            with patch.dict(os.environ,{'TELEGRAM_MARKET_NEWS_THREAD_ID':'52'}):
                queue(7, original, translated, new_topic)
                self.assertEqual(dispatch(new_topic),{'sent':1,'failed':0})
            second_story = 'Synthetic announces supply contract worth $360 million with Another Company'
            queue(8,second_story,translated.replace('340','360'),new_topic,'yahoo_priority')
            queue(9,'Breaking: '+second_story.replace('announces','announced')+'|FJ',
                  'סינתטיק פרסמה על חוזה אספקה של 360 מיליון דולר',new_topic,'scanner_yahoo')
            self.assertEqual(dispatch(closed_hour(new_topic)),{'sent':1,'failed':0})
            self.assertEqual(send.call_args.args[0].count('360'),1)

    def test_named_company_appearance_groups_fragments_independently_of_hourly_digest(self):
        from news_hourly_digest import queue_or_send
        from news_publication_gate import FLAG

        env = {'AI_TRADER_OPERATION_MODE':'news_only','NEWS_EVENTS_RUNTIME':'false',
               'STOCK_SCANNER_PUBLIC_TRANSLATION_ONLY_ENABLED':'true','STOCK_SCANNER_PUBLIC_NEWS_STRICT_QUALITY_ENABLED':'false',
               'TELEGRAM_NEWS_HOURLY_DIGEST_ENABLED':'false','TELEGRAM_NEWS_YAHOO_DIGEST_ONLY_ENABLED':'false',
               'TELEGRAM_CHAT_ID':'-100123','TELEGRAM_MARKET_NEWS_THREAD_ID':'21',FLAG:'true'}
        samples = [
            ('Synthetic CFO: Example is first confirmed launch partner for Synthetic Autos in UK',
             'אקסמפל היא שותפת ההשקה הראשונה של סינתטיק בבריטניה'),
            ('Synthetic CFO: overseas sales rose 8% in November versus last year',
             'מכירות סינתטיק מחוץ למדינה עלו 8% בנובמבר'),
        ]
        with patch.dict(os.environ,env), database.get_db_connection() as conn:
            for number,(title, shown) in enumerate(samples,1):
                at = self.clock + timedelta(minutes=number)
                provider = 'telegram_channels' if number == 1 else 'prnewswire'
                row = dict(id=number,title=title+' - UBS Conference $SYN|FJ',provider=provider,
                           published_at=news_pipeline._z(at))
                self.assertTrue(queue_or_send(conn.cursor(),row,f'market-news:{number}:v1',
                                              'market_news',shown,at,title=shown))
            page, = conn.execute("SELECT message FROM scanner_telegram_outbox WHERE event_type='news_digest'").fetchall()
            payload = json.loads(page['message'])
            self.assertEqual(payload['group'],'conference')
            self.assertEqual([item['news_id'] for item in payload['articles']],[1,2])

    def test_source_revision_resolves_review_in_normal_pipeline_without_extra_analysis(self):
        from news_hourly_digest import closed_hour, deliver
        from news_publication_gate import FLAG
        from news_quality import PUBLIC_EDITORIAL_VERSION

        env = {'AI_TRADER_OPERATION_MODE':'news_only','NEWS_EVENTS_RUNTIME':'false',
               'STOCK_SCANNER_PUBLIC_TRANSLATION_ONLY_ENABLED':'true','STOCK_SCANNER_PUBLIC_NEWS_STRICT_QUALITY_ENABLED':'false',
               'TELEGRAM_NEWS_HOURLY_DIGEST_ENABLED':'true','TELEGRAM_NEWS_YAHOO_DIGEST_ONLY_ENABLED':'false',
               'TELEGRAM_CHAT_ID':'-100123','TELEGRAM_MARKET_NEWS_THREAD_ID':'21',FLAG:'true'}
        initial = dict(self.item('telegram_channels','https://t.me/financialjuice/989'),
                       title='Synthetic Capital Discusses Its New Fund', source_excerpt='')
        revised = dict(initial, title='Synthetic Capital (SYN) Closes $6.2 Billion Growth Equity Fund')
        analyzed = []

        def analyze(rows):
            results = []
            for row in rows:
                analyzed.append(row['title'])
                title = ('סינתטיק קפיטל השלימה גיוס של 6.2 מיליארד דולר לקרן צמיחה'
                         if row['title'] == revised['title'] else 'סינתטיק קפיטל דנה בקרן החדשה שלה')
                results.append(dict(id=row['id'],title_he=title,summary_he='',interpretation_he='',
                                    quality_version=PUBLIC_EDITORIAL_VERSION,related=True,_public_translation_only=True))
            return results

        with patch.dict(os.environ,env), patch('stock_scanner.send_telegram',return_value='sent') as send:
            news_pipeline.ingest_items([initial], self.clock)
            self.assertEqual(news_pipeline.analyze_news_jobs(analyzer=analyze, at=self.clock)['alerts'], 0)
            job, = self.rows('SELECT id,status,last_error FROM scanner_news_jobs')
            self.assertEqual(job['status'], 'done')
            self.assertEqual(job['last_error'], 'publication_gate_review:material_change_not_established')
            self.assertEqual(self.rows('SELECT id FROM scanner_telegram_outbox'), [])

            revised_at = self.clock + timedelta(minutes=5)
            news_pipeline.ingest_items([revised], revised_at)
            self.assertEqual(news_pipeline.analyze_news_jobs(analyzer=analyze, at=revised_at)['alerts'], 1)
            self.assertEqual(self.rows('SELECT id,status,last_error FROM scanner_news_jobs'),
                             [{'id':job['id'],'status':'done','last_error':None}])
            news_pipeline.ingest_items([revised], revised_at + timedelta(minutes=1))
            news_pipeline.analyze_news_jobs(analyzer=analyze, at=revised_at + timedelta(minutes=1))
            self.assertEqual(analyzed, [initial['title'], revised['title']])

            at = closed_hour(revised_at)
            with patch.object(scanner_engine,'now_z',return_value=news_pipeline._z(at)):
                notice, = scanner_engine._claim_telegram_outbox()
            self.assertEqual(deliver(notice, {'telegram_enabled':True}, at, send), 'sent')
            self.assertIn('6.2 מיליארד',send.call_args.args[0])
            self.assertEqual(send.call_count, 1)

    def test_alternate_release_formats_fold_in_hourly_delivery_and_keep_corrections(self):
        from news_hourly_digest import closed_hour, deliver, queue_or_send
        from news_publication_gate import FLAG

        env = {'AI_TRADER_OPERATION_MODE':'news_only','NEWS_EVENTS_RUNTIME':'false',
               'STOCK_SCANNER_PUBLIC_TRANSLATION_ONLY_ENABLED':'true','STOCK_SCANNER_PUBLIC_NEWS_STRICT_QUALITY_ENABLED':'false',
               'TELEGRAM_NEWS_HOURLY_DIGEST_ENABLED':'true','TELEGRAM_CHAT_ID':'-100123',
               'TELEGRAM_MARKET_NEWS_THREAD_ID':'21',FLAG:'true'}
        gas = 'EIA NATURAL GAS CHANGE BCF ACTUAL -24B (FORECAST -21B, PREVIOUS -24B) $MACRO|FJ'
        alternate = 'US EIA NatGas Storage Change (BCF) 11-Sep: -24 (est -21; prev -24)'
        bulletin = 'מלאי הגז הטבעי בארה״ב ירד ב־24 מיליארד רגל מעוקב'
        revised = 'מלאי הגז הטבעי בארה״ב ירד ב־25 מיליארד רגל מעוקב'
        details = 'מלאי הגז בארה״ב ירד ב־24 מיליארד רגל מעוקב'
        extra = 'בשבוע האחרון מלאי הגז במתקני מלח עלה ב־9 מיליארד רגל מעוקב'

        def queue(i, original, translated, source_extra='', summary=''):
            now = self.clock + timedelta(minutes=i)
            stamp = news_pipeline._z(now)
            with (database.get_db_connection() as conn,
                  patch.object(scanner_engine,'now_z',return_value=stamp)):
                cur = conn.cursor()
                cur.execute("""INSERT INTO scanner_news(fingerprint,scope,title,publisher,url,published_at,
                    fetched_at,provider,content_hash,source_facts_json,title_he,summary_he,analysis_status)
                    VALUES(?,'market',?,'Example',?,?,?,'telegram_channels','v1',?,?,?,'public_translated')""",
                    (f'release-{i}',original,f'https://example.test/release-{i}',stamp,stamp,
                     json.dumps({'source_excerpt':original + source_extra}),translated,summary))
                story = dict(cur.execute('SELECT * FROM scanner_news WHERE id=?',(cur.lastrowid,)).fetchone())
                self.assertTrue(queue_or_send(cur,story,f"market-news:{story['id']}:v1",'market_news',
                                              translated,now,title=translated))
                return story['id']

        with patch.dict(os.environ,env), patch('stock_scanner.send_telegram',return_value='sent') as send:
            first = queue(1, gas, bulletin)
            queue(2, alternate, details, '\n(@example)')
            updated = queue(3, alternate, details, '\nSalt dome cavern stocks rose by 9 BCF.', extra)
            corrected = queue(4, alternate.replace(': -24',': -25'), revised)
            at = closed_hour(self.clock)
            with patch.object(scanner_engine,'now_z',return_value=news_pipeline._z(at)):
                notice, = scanner_engine._claim_telegram_outbox()
            self.assertEqual(deliver(notice, {'telegram_enabled':True}, at, send), 'sent')
            message = send.call_args.args[0]
            self.assertIn(bulletin,message)
            self.assertIn(extra,message)
            self.assertNotIn(details,message)
            self.assertIn(revised,message)
            page, = self.rows("SELECT message FROM scanner_telegram_outbox WHERE event_type='news_digest' AND status='sent'")
            self.assertEqual([r['news_id'] for r in json.loads(page['message'])['published_articles']],
                             [first, updated, corrected])

    def test_verified_analyst_trim_with_target_price_wording_reaches_the_specialist_topic(self):
        from news_hourly_digest import closed_hour
        from news_publication_gate import FLAG
        from news_quality import PUBLIC_EDITORIAL_VERSION
        from telegram_topics import thread_id_for_event

        env = {'TELEGRAM_STOCK_IMPACT_LABELS_ENABLED':'true','AI_TRADER_OPERATION_MODE':'news_only','NEWS_EVENTS_RUNTIME':'false',
               'STOCK_SCANNER_PUBLIC_TRANSLATION_ONLY_ENABLED':'true','STOCK_SCANNER_PUBLIC_NEWS_STRICT_QUALITY_ENABLED':'false',
               'TELEGRAM_NEWS_HOURLY_DIGEST_ENABLED':'true','TELEGRAM_NEWS_YAHOO_DIGEST_ONLY_ENABLED':'true',
               'TELEGRAM_CHAT_ID':'-100123','TELEGRAM_MARKET_NEWS_THREAD_ID':'21',
               'TELEGRAM_ANALYST_UPDATES_THREAD_ID':'37','TELEGRAM_ANALYST_UPDATES_TOPIC_ENABLED':'true',FLAG:'true'}
        item = dict(self.item('yahoo_priority','https://finance.yahoo.com/news/test-analyst-trim.html','SYN'),
                    title='Example Research Trims Target Price on Synthetic to $165 From $170, Keeps Buy Rating',
                    source_excerpt='')
        with patch.dict(os.environ,env):
            news_pipeline.ingest_items([item],self.clock)
            result = news_pipeline.analyze_news_jobs(analyzer=lambda rows: [
                dict(id=row['id'], title_he='אקסמפל ריסרץ׳ הורידה את מחיר היעד לסינתטיק ל־165 דולר מ־170 דולר',
                     summary_he='',interpretation_he='',quality_version=PUBLIC_EDITORIAL_VERSION,
                     related=True) for row in rows], at=self.clock)
            self.assertEqual(result['alerts'],1, (result, self.rows('SELECT last_error FROM scanner_news_jobs')))
            notices = self.rows("SELECT event_type,message FROM scanner_telegram_outbox WHERE status='pending' OR status='news_digest_pending'")
            notice, = notices
            if notice['event_type'] == 'news_digest':
                self.assertEqual(json.loads(notice['message'])['destination'],'analyst_update')
            else:
                self.assertEqual(notice['event_type'],'analyst_update')
            at = closed_hour(self.clock)
            with (patch.object(scanner_engine,'now_z',return_value=news_pipeline._z(at)),
                  patch.object(scanner_engine,'datetime',wraps=datetime) as clock,
                  patch('stock_scanner.settings',return_value={'telegram_enabled':True}),
                  patch('stock_scanner.send_telegram',return_value='sent') as send):
                clock.now.return_value = at
                self.assertEqual(scanner_engine.process_telegram_outbox(), {'sent':1,'failed':0})
            destination = send.call_args.args[2]
            if send.call_args.kwargs.get('analyst_update'):
                destination = 'analyst_update'
            self.assertEqual(thread_id_for_event(destination), 37)
            self.assertIn('🔴 הורדת מחיר יעד', send.call_args.args[0])

    def test_qualitative_regulatory_finding_reaches_public_outbox(self):
        from news_public_facts import FLAG
        from news_quality import PUBLIC_EDITORIAL_VERSION

        item = dict(self.item('ftc', 'https://example.test/fuel-report'),
                    title='Agency releases annual report on fuel markets',
                    source_excerpt='The report concludes that coordination among suppliers is unlikely.')
        env = {'AI_TRADER_OPERATION_MODE': 'news_only', FLAG: 'true',
               'STOCK_SCANNER_PUBLIC_TRANSLATION_ONLY_ENABLED': 'true',
               'STOCK_SCANNER_PUBLIC_NEWS_STRICT_QUALITY_ENABLED': 'false'}
        with patch.dict(os.environ, env):
            news_pipeline.ingest_items([item], self.clock)
            retained, = self.rows('SELECT source_facts_json FROM scanner_news')
            assert json.loads(retained['source_facts_json'])['report_findings'] == [{
                'excerpt': item['source_excerpt'], 'periods': [], 'values': [], 'assessment': 'unlikely',
            }]
            result = news_pipeline.analyze_news_jobs(analyzer=lambda rows: [
                dict(id=r['id'], title_he='הרשות פרסמה דוח על שוק הדלק',
                     summary_he='לפי הדוח, הסיכוי לתיאום בין ספקי הדלק נמוך.',
                     interpretation_he='', related=True, quality_version=PUBLIC_EDITORIAL_VERSION,
                     _public_translation_only=True) for r in rows], at=self.clock)
        self.assertEqual(result['alerts'], 1)
        notice, = self.rows("SELECT message FROM scanner_telegram_outbox WHERE event_type='market_news'")
        self.assertIn('הסיכוי לתיאום', notice['message'])

    def test_factless_report_waits_without_ai_and_resumes_when_same_document_has_facts(self):
        from news_public_facts import FLAG, MISSING
        from news_quality import PUBLIC_EDITORIAL_VERSION

        env = {'AI_TRADER_OPERATION_MODE': 'news_only', FLAG: 'true',
               'STOCK_SCANNER_PUBLIC_TRANSLATION_ONLY_ENABLED': 'true',
               'STOCK_SCANNER_PUBLIC_NEWS_STRICT_QUALITY_ENABLED': 'false'}
        item = dict(self.item('telegram_channels', 'https://example.test/same-report'),
                    title='Agency publishes a new progress report', source_excerpt='')
        with patch.dict(os.environ, env), patch.object(news_pipeline, '_default_analyzer') as analyze:
            news_pipeline.ingest_items([item], self.clock)
            self.assertEqual(news_pipeline.analyze_news_jobs(at=self.clock)['alerts'], 0)
            analyze.assert_not_called()
            job, = self.rows("SELECT status,attempts,last_error FROM scanner_news_jobs")
            self.assertEqual(job, dict(status='retry', attempts=0, last_error=MISSING))

            item.update(provider='federal_reserve',
                        source_excerpt='The agency completed the inspection of the new tracking system.')
            news_pipeline.ingest_items([item], self.clock+timedelta(minutes=2))
            now = self.clock+timedelta(minutes=2)
            self.assertEqual(news_pipeline.analyze_news_jobs(analyzer=lambda rows: [
                dict(id=r['id'], title_he='הרשות פרסמה דוח התקדמות',
                     summary_he='הרשות השלימה את הבדיקה של מערכת המעקב החדשה',
                     interpretation_he='', related=True, quality_version=PUBLIC_EDITORIAL_VERSION,
                     _public_translation_only=True) for r in rows], at=now)['alerts'], 1)
            notice, = self.rows("SELECT message FROM scanner_telegram_outbox WHERE event_type='market_news'")
            self.assertIn('השלימה את הבדיקה', notice['message'])

    def test_held_report_resumes_with_linked_official_facts_without_a_refetch(self):
        from news_public_facts import FLAG, MISSING
        from news_quality import PUBLIC_EDITORIAL_VERSION

        env = {'AI_TRADER_OPERATION_MODE': 'news_only', FLAG: 'true',
               'STOCK_SCANNER_PUBLIC_TRANSLATION_ONLY_ENABLED': 'true',
               'STOCK_SCANNER_PUBLIC_NEWS_STRICT_QUALITY_ENABLED': 'false'}
        official = 'https://www.ftc.gov/news/synthetic-progress-report'
        primary = dict(self.item('telegram_channels', 'https://t.me/synthetic/12'),
                       title='Agency publishes a new progress report', source_excerpt=official)
        release = dict(primary, provider='ftc', publisher='Synthetic official agency', url=official,
                       source_excerpt='The agency completed the inspection of its tracking system.')
        reviewed = []

        def analyze(rows):
            reviewed.extend(rows)
            return [dict(id=r['id'], title_he='הרשות פרסמה דוח התקדמות',
                         summary_he='הרשות השלימה את הבדיקה של מערכת המעקב', interpretation_he='',
                         related=True, quality_version=PUBLIC_EDITORIAL_VERSION, _public_translation_only=True)
                    for r in rows]

        with patch.dict(os.environ, env):
            news_pipeline.ingest_items([primary], self.clock)
            self.assertEqual(news_pipeline.analyze_news_jobs(analyzer=analyze, at=self.clock)['alerts'], 0)
            self.assertFalse(reviewed)
            held, = self.rows('SELECT attempts,last_error FROM scanner_news_jobs')
            self.assertEqual(held, dict(attempts=0, last_error=MISSING))

            next_at = self.clock + timedelta(minutes=1)
            unrelated = dict(release, url='https://www.ftc.gov/news/synthetic-other-release')
            news_pipeline.ingest_items([unrelated], next_at)
            self.assertEqual(news_pipeline.analyze_news_jobs(analyzer=analyze, at=next_at)['alerts'], 0)
            self.assertFalse(reviewed)

            news_pipeline.ingest_items([release], next_at)
            self.assertEqual(news_pipeline.analyze_news_jobs(analyzer=analyze, at=next_at)['alerts'], 1)
            facts = json.loads(reviewed[0]['source_facts_json'])
            self.assertEqual(facts['source_excerpt'], release['source_excerpt'])
            self.assertTrue(facts['excerpt_from_retained_release'])
            news_pipeline.ingest_items([primary, release], next_at + timedelta(minutes=1))
            self.assertEqual(news_pipeline.analyze_news_jobs(analyzer=analyze, at=next_at+timedelta(minutes=16))['alerts'], 0)
            self.assertEqual(len(reviewed), 1)
            self.assertEqual(len(self.rows("SELECT id FROM scanner_telegram_outbox WHERE event_type='market_news'")), 1)

    def test_yahoo_digest_rechecks_queued_noise_and_keeps_source_facts_after_hour_close(self):
        from news_hourly_digest import FLAG as DIGEST, YAHOO_ONLY_FLAG, closed_hour, delivery_message
        from news_public_facts import FLAG
        from news_quality import PUBLIC_EDITORIAL_VERSION

        env = {'AI_TRADER_OPERATION_MODE': 'news_only', FLAG: 'true', DIGEST: 'true', YAHOO_ONLY_FLAG: 'true',
               'STOCK_SCANNER_PUBLIC_TRANSLATION_ONLY_ENABLED': 'true',
               'STOCK_SCANNER_PUBLIC_NEWS_STRICT_QUALITY_ENABLED': 'false',
               'TELEGRAM_CHAT_ID': '-100123', 'TELEGRAM_MARKET_NEWS_THREAD_ID': '21'}
        article = dict(self.item('yahoo_priority', 'https://example.test/hourly-source-fact'),
                       title='Agency publishes a new progress report',
                       source_excerpt='The agency completed the inspection of the new tracking system.')
        filler = dict(self.item('yahoo_priority', 'https://example.test/roundup'),
                      title='Stocks to Watch: Synthetic, Example, Third Corp', source_excerpt='')
        with patch.dict(os.environ, env):
            news_pipeline.ingest_items([article, filler], self.clock)
            with patch('news_public_noise.public_noise_reason', return_value=None):
                self.assertEqual(news_pipeline.analyze_news_jobs(analyzer=lambda rows: [
                    dict(id=r['id'], title_he='הרשות פרסמה דוח התקדמות' if r['title'] == article['title']
                         else 'רשימת מניות למעקב היום',
                         summary_he='הרשות השלימה את הבדיקה של מערכת המעקב החדשה'
                         if r['title'] == article['title'] else '',
                         interpretation_he='', related=True, quality_version=PUBLIC_EDITORIAL_VERSION,
                         _public_translation_only=True) for r in rows], at=self.clock)['alerts'], 2)
            with database.get_db_connection() as conn:
                page, = conn.execute("SELECT * FROM scanner_telegram_outbox WHERE event_type='news_digest'").fetchall()
                self.assertEqual(len(json.loads(page['message'])['articles']), 2)
                _, shown = delivery_message(conn, page, closed_hour(self.clock))
                self.assertIn('השלימה את הבדיקה', shown)
                self.assertNotIn('רשימת מניות למעקב', shown)

    def test_yahoo_can_fill_results_from_its_verified_wire_without_a_watchlist(self):
        from news_events.yahoo_press_release import SOURCE_KIND
        from news_public_facts import FLAG

        ticker = 'SYN'
        item = dict(self.item('yahoo_priority', 'https://finance.yahoo.com/news/synthetic-results-123.html', ticker),
                    publisher='Business Wire', title='Synthetic reports third quarter financial results',
                    source_excerpt='', provider_tickers=[ticker], age_hours=1)
        with (patch.dict(os.environ, {'AI_TRADER_OPERATION_MODE': 'news_only', FLAG: 'true'}),
              patch.object(news_pipeline, '_priority_tickers', return_value=([(ticker, 'Synthetic')], {}, 'test')),
              patch('news_events.yahoo_metadata.fetch_news', return_value=[item, item]),
              patch('news_events.yahoo_press_release.load',
                    return_value='Synthetic reports that revenue rose to $5.2 billion.') as release):
            found = news_pipeline._fetch_yahoo_priority({}, self.clock)
        release.assert_called_once()
        self.assertEqual(found['items'][0]['source_kind'], SOURCE_KIND)
        self.assertIn('$5.2 billion', found['items'][0]['source_excerpt'])

    def test_ecb_rss_releases_publish_the_verified_highlights(self):
        from unittest.mock import MagicMock
        from news_public_facts import FLAG

        fixtures = [
            (dict(self.item('ecb', 'https://www.ecb.europa.eu//press/stats/mfi/html/ecb.mir2609~0123456789.en.html'),
                  title='Euro area bank interest rate statistics: August 2026', source_excerpt=''),
             'Composite cost-of-borrowing indicator for new loans to corporations broadly unchanged at 3.81%; '
             'indicator for new loans to households for house purchase decreased by 7 basis points to 3.45%',
             ('אוגוסט 2026', '3.81%', '3.45%', 'ירידה של 7 נ״ב')),
            (dict(self.item('ecb', 'https://www.ecb.europa.eu//press/pr/date/2026/html/ecb.pr260914~0123456789.en.html'),
                  title='ECB publishes new digital euro progress report', source_excerpt=''),
             'Work on the technical foundations progressed, with the pilot due to begin in the first half of 2028.',
             ('דוח התקדמות על האירו הדיגיטלי', 'במחצית הראשונה של 2028')),
        ]
        feeds = {f'https://www.ecb.europa.eu/rss/{name}.html': {'etag': 'seen'} for name in ('press', 'statpress')}
        env = {'AI_TRADER_OPERATION_MODE': 'news_only', FLAG: 'true',
               'STOCK_SCANNER_PUBLIC_TRANSLATION_ONLY_ENABLED': 'true',
               'STOCK_SCANNER_PUBLIC_NEWS_STRICT_QUALITY_ENABLED': 'false'}
        for item, highlight, expected in fixtures:
            source = dict(items=[item], status='ok', errors=[], checkpoint={'feeds': feeds})
            document = f'<h1>Navigation</h1><main><h1>{item["title"]}</h1><ul><li>{highlight}</li></ul></main>'
            response = MagicMock(status_code=200, headers={'Content-Type': 'text/html'})
            response.__enter__.return_value = response
            response.iter_content.return_value = [document.encode()]
            with (patch.dict(os.environ, env),
                  patch.object(news_pipeline, '_fetch_rss_collection', return_value=source),
                  patch.object(requests, 'Session') as session):
                fetch = session.return_value.__enter__.return_value.get
                fetch.return_value = response
                result = news_pipeline._fetch_ecb({}, self.clock)
                self.assertEqual(result['items'][0]['source_excerpt'], highlight)
                self.assertFalse(fetch.call_args.kwargs['allow_redirects'])
                news_pipeline.ingest_items(result['items'], self.clock)
                news_pipeline.ingest_items(result['items'], self.clock)
            messages = self.rows("SELECT message FROM scanner_telegram_outbox WHERE event_type='market_news' ORDER BY id")
            self.assertEqual(sum(all(word in row['message'] for word in expected) for row in messages), 1)
        self.assertEqual(len(messages), 2)
        self.assertEqual([r['status'] for r in self.rows('SELECT status FROM scanner_news_jobs')], ['done', 'done'])

    def test_ecb_missing_release_facts_do_not_block_unrelated_rss_items(self):
        rate = dict(self.item('ecb', 'https://unverified.example/press/stats/mfi/html/ecb.mir2609~0123456789.en.html'),
                    title='Euro area bank interest rate statistics: August 2026', source_excerpt='')
        other = dict(self.item('ecb', 'https://example.test/deposit-rate'),
                     title='ECB raises the deposit facility rate by 25 basis points')
        rss = 'https://www.ecb.europa.eu/rss/statpress.html'
        result = {'items': [rate, other], 'status': 'ok', 'errors': [],
                  'checkpoint': {'feeds': {rss: {'etag': 'sample', 'last_modified': 'sample'}}}}
        with (patch.dict(os.environ, {'AI_TRADER_OPERATION_MODE': 'news_only'}),
              patch.object(news_pipeline, '_fetch_rss_collection', return_value=result),
              patch.object(requests, 'Session') as session):
            batch = news_pipeline._fetch_ecb({}, self.clock)
        session.assert_not_called()
        self.assertEqual(batch['items'], [other])
        self.assertEqual(batch['status'], 'degraded')
        self.assertEqual(batch['checkpoint']['feeds'][rss]['etag'], '')

    def test_public_translation_rejects_a_cut_off_abbreviation(self):
        from news_quality import public_headline_complete

        original = 'ECB publishes new digital euro progress report'
        self.assertFalse(public_headline_complete(original, 'בנק המרכזי האירופי מפרסם דו'))
        self.assertFalse(public_headline_complete(original, 'בנק המרכזי האירופי מפרסם דו״'))
        self.assertTrue(public_headline_complete(original, 'הבנק המרכזי האירופי מפרסם דוח על האירו הדיגיטלי'))
        self.assertTrue(public_headline_complete('An investor hires John Doe', 'משקיע שכר את ג׳ון דו'))

    def test_yahoo_only_digest_diverts_previously_queued_news_and_keeps_other_sources_immediate(self):
        from news_hourly_digest import YAHOO_ONLY_FLAG, closed_hour
        from news_quality import PUBLIC_EDITORIAL_VERSION

        env = {'AI_TRADER_OPERATION_MODE': 'news_only',
               'STOCK_SCANNER_PUBLIC_TRANSLATION_ONLY_ENABLED': 'true',
               'STOCK_SCANNER_PUBLIC_NEWS_STRICT_QUALITY_ENABLED': 'false',
               'TELEGRAM_NEWS_HOURLY_DIGEST_ENABLED': 'true', YAHOO_ONLY_FLAG: 'false',
               'TELEGRAM_CHAT_ID': '-100123', 'TELEGRAM_MARKET_NEWS_THREAD_ID': '21'}
        cases = [
            ('yahoo_priority', 'Synthetic cuts its guidance after a supplier delay', 'סינתטיק הורידה את התחזית בעקבות עיכוב אצל ספק'),
            ('scanner_yahoo', 'Synthetic to acquire Example in a merger', 'סינתטיק תרכוש את חברת דוגמה במסגרת מיזוג'),
            ('telegram_channels', 'Independent issuer recalls products after a safety review', 'חברה אחרת מחזירה מוצרים בעקבות בדיקת בטיחות'),
        ]
        with patch.dict(os.environ, env), patch.object(scanner_engine, 'now_z', return_value=news_pipeline._z(self.clock)):
            for index, (provider, title, title_he) in enumerate(cases):
                if index == 1:
                    os.environ[YAHOO_ONLY_FLAG] = 'true'
                article = dict(self.item(provider, f'https://example.test/hourly-only-{index}',
                                         'SYN' if provider == 'scanner_yahoo' else None), title=title)
                self.assertEqual(news_pipeline.ingest_items([article], self.clock)['inserted'], 1)
                receipt = news_pipeline.analyze_news_jobs(analyzer=lambda rows: [
                    dict(id=r['id'], related=True, quality_version=PUBLIC_EDITORIAL_VERSION,
                         title_he=title_he, summary_he='', interpretation_he='',
                         relevance=.9, materiality='high', sentiment='neutral') for r in rows], at=self.clock)
                self.assertEqual(receipt['alerts'], 1, (provider, receipt))
            queued = self.rows('SELECT id,dedupe_key,status FROM scanner_telegram_outbox ORDER BY id')
            self.assertEqual([row['status'] for row in queued].count('pending'), 2)

            with (patch.object(scanner_engine, 'datetime', wraps=datetime) as clock,
                  patch('stock_scanner.settings', return_value={'telegram_enabled': True}),
                  patch('stock_scanner.send_telegram', return_value='sent') as send):
                clock.now.return_value = self.clock
                self.assertEqual(scanner_engine.process_telegram_outbox(), {'sent': 1, 'failed': 0})
                self.assertIn(cases[2][2], send.call_args.args[0])
                first, = self.rows('SELECT id,dedupe_key,status FROM scanner_telegram_outbox WHERE id=?', (queued[0]['id'],))
                self.assertEqual(first, {**queued[0], 'status': 'news_digest_member'})
                close = closed_hour(self.clock)
                clock.now.return_value = close
                with patch.object(scanner_engine, 'now_z', return_value=news_pipeline._z(close)):
                    self.assertEqual(scanner_engine.process_telegram_outbox(), {'sent': 1, 'failed': 0})
                self.assertEqual(send.call_count, 2)
                self.assertIn(cases[0][2], send.call_args.args[0])
                self.assertIn(cases[1][2], send.call_args.args[0])

    def test_yahoo_only_has_no_immediate_fallback_when_digest_unavailable(self):
        from news_hourly_digest import FLAG, YAHOO_ONLY_FLAG, queue_or_send

        article = dict(id=1, provider='yahoo_priority', title='Synthetic cuts guidance today',
                       published_at=news_pipeline._z(self.clock))
        env = {'AI_TRADER_OPERATION_MODE': 'news_only', YAHOO_ONLY_FLAG: 'true', FLAG: 'false'}
        with patch.dict(os.environ, env), database.get_db_connection() as conn:
            self.assertFalse(queue_or_send(conn.cursor(), article, 'market-news:1:v1', 'market_news',
                'סינתטיק הורידה את התחזית', self.clock, title='סינתטיק הורידה את התחזית'))
            self.assertEqual(conn.execute('SELECT COUNT(*) n FROM scanner_telegram_outbox').fetchone()['n'], 0)

    def test_yahoo_digest_rechecks_other_source_receipt_without_discarding_new_facts(self):
        from news_hourly_digest import YAHOO_ONLY_FLAG, closed_hour, delivery_message
        from news_quality import PUBLIC_EDITORIAL_VERSION

        env = {'AI_TRADER_OPERATION_MODE': 'news_only',
               'STOCK_SCANNER_PUBLIC_TRANSLATION_ONLY_ENABLED': 'true',
               'STOCK_SCANNER_PUBLIC_NEWS_STRICT_QUALITY_ENABLED': 'false',
               'TELEGRAM_NEWS_HOURLY_DIGEST_ENABLED': 'true', YAHOO_ONLY_FLAG: 'true',
               'TELEGRAM_CHAT_ID': '-100123', 'TELEGRAM_MARKET_NEWS_THREAD_ID': '21'}
        with patch.dict(os.environ, env):
            titles = ['Synthetic cuts its guidance after a supplier delay', 'סינתטיק הורידה את התחזית בעקבות עיכוב באספקה']
            article = dict(self.item('yahoo_priority', 'https://example.test/yahoo-late-dedup'),
                           title=titles[0], source_excerpt='')
            news_pipeline.ingest_items([article], self.clock)
            news_pipeline.analyze_news_jobs(analyzer=lambda rows: [
                dict(id=r['id'], related=True, quality_version=PUBLIC_EDITORIAL_VERSION,
                     title_he=titles[1], summary_he='', interpretation_he='',
                     _public_translation_only=True) for r in rows], at=self.clock)
            close = closed_hour(self.clock)
            with database.get_db_connection() as conn:
                page, = conn.execute("SELECT * FROM scanner_telegram_outbox WHERE event_type='news_digest'").fetchall()
                self.assertIsNotNone(delivery_message(conn, page, close))
                conn.execute("""INSERT INTO scanner_news(fingerprint,scope,title,publisher,url,published_at,
                    fetched_at,provider,content_hash,analysis_status) VALUES('external','market',?,'Independent',
                    'https://example.test/independent',?,?,'telegram_channels','other-version','analyzed')""",
                    (titles[0] + ' |FJ', article['published_at'], article['published_at']))
                peer = conn.execute("SELECT id FROM scanner_news WHERE fingerprint='external'").fetchone()['id']
                stamp = news_pipeline._z(self.clock)
                conn.execute("""INSERT INTO scanner_telegram_outbox(dedupe_key,event_type,message,status,
                    attempts,created_at,sent_at,next_attempt_at) VALUES(?,'market_news','mock','sent',1,?,?,?)""",
                    (f'market-news:{peer}:other-version', stamp, stamp, stamp))
                self.assertIsNone(delivery_message(conn, page, close))
                detail = 'החברה זיהתה ספק נוסף באוהיו'
                conn.execute("UPDATE scanner_news SET source_facts_json=?,summary_he=? WHERE provider='yahoo_priority'",
                             (json.dumps({'source_excerpt': 'The company identified a second supplier in Ohio.'}), detail))
                self.assertIn(detail, delivery_message(conn, page, close)[1])

    def test_hourly_digest_folds_same_event_and_commits_only_confirmed_publications(self):
        from news_hourly_digest import closed_hour, deliver, delivery_message, queue_or_send

        env = {'AI_TRADER_OPERATION_MODE': 'news_only', 'NEWS_EVENTS_RUNTIME': 'false',
               'STOCK_SCANNER_PUBLIC_TRANSLATION_ONLY_ENABLED': 'true',
               'STOCK_SCANNER_PUBLIC_NEWS_STRICT_QUALITY_ENABLED': 'false',
               'TELEGRAM_NEWS_HOURLY_DIGEST_ENABLED': 'true', 'TELEGRAM_NEWS_YAHOO_DIGEST_ONLY_ENABLED': 'true',
               'TELEGRAM_CHAT_ID': '-100123', 'TELEGRAM_MARKET_NEWS_THREAD_ID': '21'}
        title = 'Synthetic cuts its guidance after a supplier delay'
        title_he = 'סינתטיק הורידה את התחזית בעקבות עיכוב אצל ספק'
        excerpt = 'Synthetic said the delay at its largest supplier will last until the end of March.'
        detail = 'סינתטיק חתמה עם ספק חלופי בהיקף חמישה מיליון דולר'
        close = closed_hour(self.clock)

        def queue(conn, index, source, original, translated, excerpt, summary, at):
            cur = conn.cursor()
            cur.execute("""INSERT INTO scanner_news(fingerprint,scope,title,publisher,url,published_at,fetched_at,
                provider,content_hash,source_facts_json,title_he,summary_he,analysis_status)
                VALUES(?,'market',?,'Syndicated',?,?,?,?,'version-one',?,?,?,'public_translated')""",
                (f'digest-{index}', original, f'https://example.test/item-{index}', news_pipeline._z(self.clock),
                 news_pipeline._z(at), source, json.dumps({'source_excerpt': excerpt}), translated, summary))
            row = dict(conn.execute('SELECT * FROM scanner_news WHERE id=?', (cur.lastrowid,)).fetchone())
            self.assertTrue(queue_or_send(cur, row, f"market-news:{row['id']}:version-one", 'market_news',
                translated, at, title=translated, detail=summary))
            return row['id']

        with patch.dict(os.environ, env):
            with database.get_db_connection() as conn:
                original = queue(conn, 1, 'yahoo_priority', title, title_he, excerpt, '', self.clock)
                queue(conn, 2, 'scanner_yahoo', title + ' |FJ', title_he, excerpt, '', self.clock)
                update = queue(conn, 3, 'scanner_yahoo', title, title_he,
                               excerpt + ' Synthetic signed a $5 million contract with an alternative supplier.',
                               detail, self.clock)
                queue(conn, 4, 'yahoo_priority', 'Synthetic settles its dispute with a supplier in Delaware',
                      'סינתטיק חתמה על הסדר עם ספק בדלאוור', '', '', self.clock)
                page, = conn.execute("SELECT * FROM scanner_telegram_outbox WHERE event_type='news_digest'").fetchall()
                _, message = delivery_message(conn, page, close)
                self.assertEqual(message.count(title_he), 1)
                self.assertIn('עדכון · ' + detail, message)
                self.assertIn('ספק בדלאוור', message)
            with patch.object(scanner_engine, 'now_z', return_value=news_pipeline._z(close)):
                claimed, = scanner_engine._claim_telegram_outbox()
            with patch('stock_scanner.send_telegram', return_value='sent') as send:
                self.assertEqual(deliver(claimed, {'telegram_enabled': True}, close, send), 'sent')
                send.assert_called_once()
            with database.get_db_connection() as conn:
                sent, = conn.execute("SELECT message FROM scanner_telegram_outbox WHERE status='sent'").fetchall()
                included = json.loads(sent['message'])['published_articles']
                self.assertEqual([row['news_id'] for row in included[:2]], [original, update])
                queue(conn, 5, 'scanner_yahoo', title, title_he, excerpt, '', close)
                next_page, = conn.execute("SELECT * FROM scanner_telegram_outbox WHERE status='news_digest_pending'").fetchall()
                self.assertIsNone(delivery_message(conn, next_page, closed_hour(close)))

    def test_hourly_digest_preserves_order_and_only_sends_after_hour_close(self):
        from news_hourly_digest import closed_hour
        from news_quality import PUBLIC_EDITORIAL_VERSION
        from telegram_presentation import telegram_text
        from telegram_topics import with_news_community_link

        env = {'AI_TRADER_OPERATION_MODE': 'news_only',
               'STOCK_SCANNER_PUBLIC_TRANSLATION_ONLY_ENABLED': 'true',
               'STOCK_SCANNER_PUBLIC_NEWS_STRICT_QUALITY_ENABLED': 'false',
               'TELEGRAM_NEWS_HOURLY_DIGEST_ENABLED': 'true',
               'TELEGRAM_CHAT_ID': '-100123', 'TELEGRAM_MARKET_NEWS_THREAD_ID': '21'}
        candidates = [
            ('Zacks', 'Valuation recap for Synthetic common stock', 'סקירת תמחור למניית סינתטיק'),
            ('Motley Fool', 'Market commentary on the Example issuer', 'סקירת השקעות על חברת דוגמה'),
            ('Zacks', 'Synthetic cuts guidance after a supplier delay', 'סינתטיק הורידה את תחזיתה בעקבות עיכוב'),
        ]

        with patch.dict(os.environ, env):
            for index,(publisher,title,title_he) in enumerate(candidates):
                article = dict(self.item('yahoo_priority', f'https://finance.yahoo.com/news/fixture-digest-{index}', 'SYN'),
                               publisher=publisher, title=title)
                news_pipeline.ingest_items([article], self.clock)
                news_pipeline.analyze_news_jobs(analyzer=lambda rows: [
                    dict(id=row['id'], title_he=title_he, summary_he='', interpretation_he='',
                         related=True, quality_version=PUBLIC_EDITORIAL_VERSION) for row in rows], at=self.clock)
            items = self.rows('SELECT event_type,status,next_attempt_at FROM scanner_telegram_outbox ORDER BY id')
            self.assertEqual([item['status'] for item in items].count('news_digest_member'), 2)
            self.assertEqual([item['status'] for item in items].count('news_digest_pending'), 1)
            self.assertEqual([item['status'] for item in items].count('pending'), 1)
            close = closed_hour(self.clock)
            due = next(item['next_attempt_at'] for item in items if item['event_type']=='news_digest')
            self.assertEqual(due, news_pipeline._z(close))
            with patch.object(scanner_engine,'now_z',return_value=news_pipeline._z(close-timedelta(seconds=1))):
                early = scanner_engine._claim_telegram_outbox()
            self.assertFalse(any(row['event_type']=='news_digest' for row in early))

            with patch.object(scanner_engine,'now_z',return_value=news_pipeline._z(close)),                  patch.object(scanner_engine,'datetime',wraps=datetime) as clock,                  patch('stock_scanner.settings',return_value={'telegram_enabled':True}),                  patch('stock_scanner.send_telegram',return_value='sent') as send:
                clock.now.return_value = close
                self.assertEqual(scanner_engine.process_telegram_outbox(), {'sent':1,'failed':0})
            self.assertEqual(send.call_count,1)
            body, _, event_type = send.call_args.args
            self.assertEqual(event_type,'market_news')
            self.assertIn('סקירת תמחור למניית סינתטיק', body)
            self.assertIn('סקירת השקעות על חברת דוגמה', body)
            shown = telegram_text(with_news_community_link(body, event_type))
            self.assertIn('סקירת תמחור למניית סינתטיק\n\n\u200f• ', shown)
            self.assertNotIn('הורידה את תחזיתה',body)
            self.assertTrue(send.call_args.kwargs['require_receipt'])
            self.assertEqual(self.rows("SELECT status FROM scanner_telegram_outbox WHERE event_type='news_digest'")[0]['status'],'sent')

    def test_watchlist_settlement_wire_repeat_only_after_confirmed_delivery(self):
        from news_quality import PUBLIC_EDITORIAL_VERSION

        env = {'AI_TRADER_OPERATION_MODE':'news_only', 'NEWS_EVENTS_RUNTIME':'false',
               'STOCK_SCANNER_PUBLIC_TRANSLATION_ONLY_ENABLED':'true',
               'STOCK_SCANNER_PUBLIC_NEWS_STRICT_QUALITY_ENABLED':'false',
               'TELEGRAM_NEWS_HOURLY_DIGEST_ENABLED':'true', 'TELEGRAM_NEWS_SINGLE_POSTS_ENABLED':'true',
               'TELEGRAM_NEWS_PUBLICATION_GATE_ENABLED':'true', 'TELEGRAM_NEWS_YAHOO_DIGEST_ONLY_ENABLED':'true',
               'TELEGRAM_CHAT_ID':'-100123', 'TELEGRAM_PERSONAL_NEWS_THREAD_ID':'41'}
        original = 'Acme Cloud to pay $1 billion and let customers opt out of its service in FTC settlement'
        shown = 'אקמי תשלם מיליארד דולר ותאפשר ללקוחות לבטל את השירות במסגרת הסדר עם ה-FTC'
        repeat = 'במיוחד - ' + shown.replace('לבטל את', 'לוותר על')

        def publish(i, at, title, translated, provider='yahoo_priority'):
            item = dict(self.item(provider, f'https://example.test/payment/{i}', 'ACME'),
                        title=title, source_excerpt=title if provider == 'telegram_channels' else '',
                        published_at=at.isoformat())
            with (patch.object(scanner_engine, 'now_z', return_value=news_pipeline._z(at)),
                  patch.object(scanner_engine, 'datetime', wraps=datetime) as clock):
                clock.now.return_value = at
                news_pipeline.ingest_items([item], at)
                result = news_pipeline.analyze_news_jobs(analyzer=lambda rows: [
                    dict(id=r['id'], related=True, title_he=translated, summary_he='', interpretation_he='',
                         quality_version=PUBLIC_EDITORIAL_VERSION, duplicate_of=0) for r in rows], at=at)
                self.assertEqual(result['alerts'], 1)
                return scanner_engine.process_telegram_outbox()

        with (patch.dict(os.environ, env), patch('stock_scanner.settings', return_value={'telegram_enabled':True}),
              patch('stock_scanner.send_telegram', return_value='sent') as send):
            with patch.object(scanner_engine, 'now_z', return_value=news_pipeline._z(self.clock)):
                scanner_engine.set_news_watchlist('ACME', 'Acme Cloud')
            self.assertEqual(publish(1, self.clock, original + ' $ACME|FJ', shown, 'telegram_channels'),
                             {'sent':1, 'failed':0})
            later = self.clock + timedelta(minutes=47)
            self.assertEqual(publish(2, later, 'EXCLUSIVE-' + original, repeat), {'sent':0, 'failed':0})
            self.assertEqual(send.call_count, 1)
            self.assertEqual(send.call_args.args[2], 'watchlist_news')
            changed, copy = original.replace('$1', '$2'), shown.replace('מיליארד', '2 מיליארד')
            send.return_value = 'failed'
            self.assertEqual(publish(3, later + timedelta(minutes=1), changed, copy), {'sent':0, 'failed':1})
            send.return_value = 'sent'
            self.assertEqual(publish(4, later + timedelta(minutes=2), 'EXCLUSIVE-' + changed, copy),
                             {'sent':1, 'failed':0})
            self.assertIn('2 מיליארד', send.call_args.args[0])
            self.assertEqual(len(self.rows('SELECT id FROM scanner_news')), 4)

    def test_watchlist_digest_revalidates_destination_and_subscription(self):
        from news_hourly_digest import closed_hour, delivery_message
        from news_quality import PUBLIC_EDITORIAL_VERSION

        env = {'AI_TRADER_OPERATION_MODE':'news_only',
               'STOCK_SCANNER_PUBLIC_TRANSLATION_ONLY_ENABLED':'true',
               'STOCK_SCANNER_PUBLIC_NEWS_STRICT_QUALITY_ENABLED':'false',
               'TELEGRAM_NEWS_HOURLY_DIGEST_ENABLED':'true', 'TELEGRAM_CHAT_ID':'-100123',
               'TELEGRAM_PERSONAL_NEWS_THREAD_ID':'41'}
        article = dict(self.item('yahoo_priority','https://finance.yahoo.com/news/issuer-watch-fixture.html','MU'),
                       publisher='Zacks',title='Valuation recap for Micron common stock')
        with patch.dict(os.environ,env):
            scanner_engine.set_news_watchlist('MU','Micron Technology')
            news_pipeline.ingest_items([article],self.clock)
            news_pipeline.analyze_news_jobs(analyzer=lambda rows: [
                dict(id=r['id'],related=True,quality_version=PUBLIC_EDITORIAL_VERSION,
                     title_he='סקירת תמחור למניית מיקרון',summary_he='',interpretation_he='') for r in rows],
                at=self.clock)
            queued, = self.rows("SELECT * FROM scanner_telegram_outbox WHERE event_type='news_digest'")
            close=closed_hour(self.clock)
            with database.get_db_connection() as conn:
                destination, message = delivery_message(conn,queued,close)
                self.assertEqual(destination,'watchlist_news')
                self.assertIn('MU · סקירת תמחור',message)
                with patch.dict(os.environ,{'TELEGRAM_PERSONAL_NEWS_THREAD_ID':'42'}):
                    self.assertIsNone(delivery_message(conn,queued,close))
                conn.execute("UPDATE scanner_news_watchlist SET enabled=0 WHERE ticker='MU'")
                self.assertIsNone(delivery_message(conn,queued,close))

    def test_conference_grouping_requires_named_event_and_protects_material_statement(self):
        from news_hourly_digest import style

        def grouped(title):
            return style({'provider':'telegram_channels','title':title})

        first = grouped('Synthetic CFO: We are comfortable with the current server plans - UBS Conference $SYN|FJ')
        self.assertEqual(first, ('conference','synthetic|cfo|ubs conference'))
        self.assertEqual(grouped('Synthetic CFO: The engineering schedule remains on plan - UBS Conference $SYN|FJ'),first)
        self.assertIsNone(grouped('Synthetic CFO: The engineering schedule remains on plan $SYN|FJ'))
        self.assertIsNone(grouped('Synthetic CFO: We cut our forecast after a supplier delay - UBS Conference $SYN|FJ'))
        self.assertNotEqual(grouped('Synthetic CFO: The engineering schedule remains on plan - UBS Investor Day $SYN|FJ'),first)

    def test_conference_notices_in_same_ingestion_window_keep_distinct_source_hours(self):
        from news_hourly_digest import queue_or_send

        env = {'AI_TRADER_OPERATION_MODE':'news_only',
               'STOCK_SCANNER_PUBLIC_TRANSLATION_ONLY_ENABLED':'true',
               'STOCK_SCANNER_PUBLIC_NEWS_STRICT_QUALITY_ENABLED':'false',
               'TELEGRAM_NEWS_HOURLY_DIGEST_ENABLED':'true', 'TELEGRAM_CHAT_ID':'-100123',
               'TELEGRAM_MARKET_NEWS_THREAD_ID':'41'}
        original = 'Synthetic CFO: The engineering schedule remains on plan - UBS Conference $SYN|FJ'
        # Processing time is shared and both were published on the same day;
        # the matching issuer, speaker and event title cannot prove one release.
        with patch.dict(os.environ,env), database.get_db_connection() as conn:
            for index,age in ((1,1),(2,2)):
                row = dict(id=index,title=original,provider='telegram_channels',
                           published_at=news_pipeline._z(self.clock-timedelta(hours=age)))
                self.assertTrue(queue_or_send(conn.cursor(),row,f'stock-news:{index}:v1:SYN',
                    'stock_news','עדכון חברה',self.clock,title='לוח הזמנים של המוצר נשאר בתוקף'))
            rows = conn.execute("SELECT id FROM scanner_telegram_outbox WHERE event_type='news_digest'").fetchall()
            self.assertEqual(len(rows),2)

    def test_central_bank_briefing_keeps_unique_facts_and_sends_policy_decision_immediately(self):
        from news_hourly_digest import deliver, delivery_message, queue_or_send
        from news_publication_gate import FLAG
        from news_central_bank_briefing import briefing_key
        from news_public_facts import FLAG as FACTS_FLAG

        self.assertFalse(briefing_key('BoE Governor: policy rate raised to 4.25% from 4%|FJ'))
        self.assertFalse(briefing_key('RBI chief: raises rates by half a percentage point|FJ'))
        self.assertTrue(briefing_key('RBI chief: standing deposit facility rate raised to 5.75%|FJ'))

        env = {'AI_TRADER_OPERATION_MODE':'news_only','NEWS_EVENTS_RUNTIME':'false',
               'STOCK_SCANNER_PUBLIC_TRANSLATION_ONLY_ENABLED':'true','STOCK_SCANNER_PUBLIC_NEWS_STRICT_QUALITY_ENABLED':'false',
               'TELEGRAM_NEWS_HOURLY_DIGEST_ENABLED':'false','TELEGRAM_NEWS_YAHOO_DIGEST_ONLY_ENABLED':'false',
               'TELEGRAM_CHAT_ID':'-100123','TELEGRAM_MARKET_NEWS_THREAD_ID':'21',FLAG:'true',FACTS_FLAG:'true'}

        def queue(index, original, translated, *, source_minutes=None):
            at = self.clock + timedelta(minutes=index)
            published = self.clock + timedelta(minutes=index if source_minutes is None else source_minutes)
            with database.get_db_connection() as conn:
                cur = conn.cursor()
                cur.execute("""INSERT INTO scanner_news(fingerprint,scope,title,publisher,url,published_at,
                    fetched_at,provider,content_hash,source_facts_json,title_he,analysis_status)
                    VALUES(?,'market',?,'Synthetic',?,?,?,'telegram_channels','v1',?,?,'public_translated')""",
                    (f'brief-{index}',original,f'https://example.test/brief-{index}',news_pipeline._z(published),
                     news_pipeline._z(at),json.dumps({'source_excerpt':original}),translated))
                news_id = cur.lastrowid
                row = dict(cur.execute('SELECT * FROM scanner_news WHERE id=?',(news_id,)).fetchone())
                self.assertTrue(queue_or_send(cur,row,f'market-news:{news_id}:v1','market_news',
                                              translated,at,title=translated))
                return news_id

        with patch.dict(os.environ,env), patch('stock_scanner.send_telegram',return_value='sent') as send:
            queue(0,'Bank of England Governor: GDP growth upgraded to 1.5% for FY27|FJ',
                  'תחזית צמיחת התמ״ג הועלתה ל־1.5%')
            better = queue(2,'BoE Governor: FY27 real GDP expansion projected at 1.5% (prior 1.1%)|FJ',
                           'תחזית צמיחת התמ״ג עומדת על 1.5%')
            quarter = queue(4,'BoE Governor: Q3 FY27 real GDP growth estimated at 1.5%, up from 0.9% previously|FJ',
                            'תחזית צמיחת התמ״ג ברבעון השלישי עומדת על 1.5%')
            queue(6,'Reserve Bank of Australia Governor: GDP growth upgraded to 1.7% for FY27|FJ',
                  'תחזית צמיחת התמ״ג באוסטרליה הועלתה ל־1.7%')
            queue(7,'Bank of England raises its policy rate to 4.25% from 4.0%',
                  'הבנק המרכזי של בריטניה העלה את הריבית ל־4.25%')
            pages = self.rows("SELECT * FROM scanner_telegram_outbox WHERE event_type='news_digest' ORDER BY id")
            self.assertEqual(len(pages),2)
            self.assertEqual(len(self.rows("SELECT id FROM scanner_telegram_outbox WHERE event_type='market_news' AND status='pending'")),1)
            first = pages[0]
            due = news_pipeline._parse_time(first['next_attempt_at'])
            self.assertLess(due-self.clock,timedelta(minutes=20))
            with database.get_db_connection() as conn, patch.dict(os.environ,{FLAG:'false'}):
                self.assertIsNone(delivery_message(conn,first,due))
            with database.get_db_connection() as conn:
                conn.execute("UPDATE scanner_telegram_outbox SET status='news_digest_sending' WHERE id=?",(first['id'],))
            self.assertEqual(deliver(first,{'telegram_enabled':True},due,send),'sent')
            message = send.call_args.args[0]
            self.assertIn('הבנק המרכזי של בריטניה',message)
            self.assertEqual(message.count('1.5%'),2)
            self.assertIn('1.1%',message)
            self.assertIn('0.9%',message)
            saved, = self.rows("SELECT message FROM scanner_telegram_outbox WHERE status='sent'")
            self.assertEqual([r['news_id'] for r in json.loads(saved['message'])['published_articles']],[better,quarter])
            queue(19,'BoE Governor: GDP growth upgraded to 1.5% for FY27|FJ',
                  'תחזית צמיחת התמ״ג הועלתה ל־1.5%',source_minutes=9)
            late, = self.rows("SELECT * FROM scanner_telegram_outbox WHERE event_type='news_digest' ORDER BY id DESC LIMIT 1")
            at = news_pipeline._parse_time(late['next_attempt_at'])
            with database.get_db_connection() as conn:
                conn.execute("UPDATE scanner_telegram_outbox SET status='news_digest_sending' WHERE id=?",(late['id'],))
            self.assertEqual(deliver(late,{'telegram_enabled':True},at,send),'cancelled')
            self.assertEqual(send.call_count,1)

    def test_news_only_discards_raw_ownership_notice_before_ai(self):
        env = {'AI_TRADER_OPERATION_MODE': 'news_only',
               'STOCK_SCANNER_PUBLIC_TRANSLATION_ONLY_ENABLED': 'true',
               'STOCK_SCANNER_PUBLIC_NEWS_STRICT_QUALITY_ENABLED': 'false'}
        atom = dict(self.item('sec_edgar', 'https://www.sec.gov/Archives/form4.html', 'PPG'),
                    title='4 - PPG INDUSTRIES INC (0000079879) (Issuer)',
                    source_kind='filing_metadata', source_excerpt='Filed: 2026-12-01 AccNo: 0000079879-26-000337 Size: 6 KB')
        submission = dict(atom, url='https://www.sec.gov/Archives/form4a.html', title='Synthetic issuer — SEC 4/A')
        with patch.dict(os.environ, env):
            news_pipeline.ingest_items([atom, submission], self.clock)
            with patch.object(news_pipeline, '_default_analyzer') as analyze:
                for _ in range(2):
                    results = news_pipeline.analyze_news_jobs(at=self.clock)
                    self.assertEqual(results['alerts'], 0)
            analyze.assert_not_called()
            self.assertEqual([r['last_error'] for r in self.rows("SELECT last_error FROM scanner_news_jobs")],
                             ['public_news_sec_ownership_metadata'] * 2)

    def test_yahoo_related_ticker_cannot_turn_bloom_energy_into_google_watchlist_news(self):
        from news_quality import PUBLIC_EDITORIAL_VERSION
        from news_subscriptions import personal_delivery_message

        env = {'AI_TRADER_OPERATION_MODE': 'news_only',
               'STOCK_SCANNER_PUBLIC_TRANSLATION_ONLY_ENABLED': 'true',
               'STOCK_SCANNER_PUBLIC_NEWS_STRICT_QUALITY_ENABLED': 'false'}
        scanner_engine.set_news_watchlist('GOOGL', 'Alphabet Inc.')
        unrelated = dict(self.item('yahoo_priority', 'https://finance.yahoo.com/news/bloom-target.html', 'BE'),
                         title='Bloom Energy’s $4.6 Billion Revenue Target Could Change Its Stock Outlook',
                         source_kind='headline_metadata', tickers=['AEP', 'BE', 'GEV', 'GOOG', 'PLUG'])
        relevant = dict(self.item('yahoo_priority', 'https://finance.yahoo.com/news/google-deal.html', 'GOOG'),
                        title='Google agrees to acquire Example Networks in cash', tickers=['GOOG'])

        def analyzed(rows):
            return [dict(id=row['id'], title_he='חברת הטכנולוגיה פרסמה עדכון חשוב',
                         summary_he='', interpretation_he='', related=True,
                         quality_version=PUBLIC_EDITORIAL_VERSION) for row in rows]

        with patch.dict(os.environ, env):
            news_pipeline.ingest_items([unrelated, relevant], self.clock)
            news_pipeline.analyze_news_jobs(analyzer=analyzed, at=self.clock)
            retained, = self.rows("SELECT id,content_hash FROM scanner_news WHERE title=?", (unrelated['title'],))
            older_delivery = {'dedupe_key': f"watchlist-news:{retained['id']}:{retained['content_hash']}:GOOGL"}
            self.assertIsNone(personal_delivery_message(older_delivery))
            event, = self.rows("SELECT * FROM scanner_telegram_outbox WHERE event_type='watchlist_news'")
            genuine, = self.rows("SELECT id FROM scanner_news WHERE title=?", (relevant['title'],))
            self.assertTrue(event['dedupe_key'].startswith(f"watchlist-news:{genuine['id']}:"))
            self.assertTrue(event['dedupe_key'].endswith(':GOOGL'))
            self.assertIn('GOOGL', personal_delivery_message(event))
            self.assertEqual(len(self.rows("SELECT id FROM scanner_telegram_outbox WHERE event_type='stock_news'")),1)

    def test_public_noise_is_checked_after_translation_explanation_and_duplicates(self):
        from news_quality import translate_public_news

        env = {'AI_TRADER_OPERATION_MODE': 'news_only',
               'STOCK_SCANNER_PUBLIC_TRANSLATION_ONLY_ENABLED': 'true',
               'STOCK_SCANNER_PUBLIC_NEWS_STRICT_QUALITY_ENABLED': 'false'}
        cases = [
            dict(self.item('telegram_channels', 'https://t.me/financialjuice/933'),
                 title='Prediction: a rally in the markets this winter'),
            dict(self.item('yahoo_priority', 'https://finance.yahoo.com/news/example.html', 'SYN'),
                 title='Synthetic to present at the Nasdaq Investor Conference'),
            dict(self.item('telegram_channels', 'https://t.me/financialjuice/934'),
                 title='Fear & Greed Index: 34/100 - Fear|FJ', source_excerpt=''),
            dict(self.item('yahoo_priority', 'https://finance.yahoo.com/news/roundup.html'),
                 title='Stocks to Watch Recap: Synthetic, Example, Third Corp', source_excerpt=''),
        ]
        order = []

        def model(stage, _function, *_args, **_kwargs):
            order.append(stage)
            if stage == 'public_translation':
                return {'title_he': 'כתבה על שוק ההון ועל הודעה', 'summary_he': ''}
            return {'interpretation_he': ''}

        def duplicate(_row, _facts):
            order.append('deduplication')
            return 0

        with patch.dict(os.environ, env):
            self.assertEqual(news_pipeline.ingest_items(cases, self.clock)['inserted'], len(cases))
            with patch('news_quality.news_call', side_effect=model), patch('news_quality._public_duplicate', side_effect=duplicate):
                results = news_pipeline.analyze_news_jobs(
                    analyzer=lambda rows: [translate_public_news(row, explain=True) for row in rows],
                    at=self.clock, limit=len(cases))
            self.assertEqual(order, ['public_translation', 'public_explanation', 'deduplication'] * len(cases))
            self.assertEqual(results['analyzed'], len(cases))
            self.assertFalse(self.rows("SELECT id FROM scanner_telegram_outbox"))
            self.assertEqual({r['last_error'] for r in self.rows("SELECT last_error FROM scanner_news_jobs")},
                             {'public_news_opinion_format', 'public_news_conference_notice',
                              'public_news_market_score_snapshot', 'public_news_symbol_roundup'})

    def test_earnings_with_a_conference_notice_keep_the_reported_results(self):
        from news_public_noise import public_noise_reason

        title = 'Synthetic reports Q3 results: revenue was $20 million; to present at Nasdaq Investor Conference'
        self.assertIsNone(public_noise_reason({'title': title}))
        self.assertEqual(public_noise_reason({'title': 'Synthetic to present at Nasdaq Investor Conference'}),
                         'public_news_conference_notice')

    def test_live_queue_skips_only_source_proven_holds_and_keeps_useful_news(self):
        from news_quality import PUBLIC_EDITORIAL_VERSION

        env = {'AI_TRADER_OPERATION_MODE': 'news_only', 'NEWS_EVENTS_RUNTIME': 'false',
               'STOCK_SCANNER_PUBLIC_TRANSLATION_ONLY_ENABLED': 'true',
               'STOCK_SCANNER_PUBLIC_NEWS_STRICT_QUALITY_ENABLED': 'false',
               'TELEGRAM_NEWS_PUBLICATION_GATE_ENABLED': 'true',
               'TELEGRAM_MARKET_NEWS_THREAD_ID': '21', 'TELEGRAM_STOCK_NEWS_THREAD_ID': '21'}
        headlines = [
            ('SYN', 'Synthetic to present at the Nasdaq Investor Conference'),
            ('SYN', 'Top 3 stocks to buy right now according to Wall Street'),
            ('SYN', 'Synthetic agrees to acquire Example Networks for $20 million'),
        ]
        articles = [dict(self.item('yahoo_priority', f'https://finance.yahoo.com/news/source-screen-{i}.html', ticker),
                         title=title, source_excerpt='') for i, (ticker, title) in enumerate(headlines)]

        def translate(rows):
            return [dict(id=row['id'], related=True, quality_version=PUBLIC_EDITORIAL_VERSION,
                         title_he='חברת סינתטיק הודיעה על רכישה תמורת 20 מיליון דולר', summary_he='') for row in rows]

        with patch.dict(os.environ, env), patch.object(news_pipeline, '_default_analyzer', side_effect=translate) as model:
            news_pipeline.ingest_items(articles, self.clock)
            self.assertEqual(news_pipeline.analyze_news_jobs(at=self.clock)['analyzed'], 1)
            self.assertEqual([row['title'] for row in model.call_args.args[0]], [headlines[2][1]])
            rows = self.rows('''SELECT n.title,n.analysis_status,j.attempts,j.last_error FROM scanner_news n
                JOIN scanner_news_jobs j ON j.news_id=n.id ORDER BY n.id''')
            self.assertEqual([(row['analysis_status'], row['attempts'], row['last_error']) for row in rows[:2]], [
                ('rejected', 0, 'public_news_conference_notice'),
                ('rejected', 0, 'publication_gate_hold:public_quality_opinion_or_promotion'),
            ])
            correction = dict(articles[0], title='Synthetic reports Q3 results: revenue was $20 million')
            news_pipeline.ingest_items([correction], self.clock + timedelta(minutes=1))
            self.assertEqual(news_pipeline.analyze_news_jobs(at=self.clock + timedelta(minutes=1))['analyzed'], 1)
            self.assertEqual([row['title'] for row in model.call_args.args[0]], [correction['title']])

    def test_live_queue_keeps_watchlist_alias_and_review_candidates(self):
        env = {'AI_TRADER_OPERATION_MODE': 'news_only', 'NEWS_EVENTS_RUNTIME': 'false',
               'STOCK_SCANNER_PUBLIC_TRANSLATION_ONLY_ENABLED': 'true',
               'STOCK_SCANNER_PUBLIC_NEWS_STRICT_QUALITY_ENABLED': 'false',
               'TELEGRAM_NEWS_PUBLICATION_GATE_ENABLED': 'true',
               'TELEGRAM_MARKET_NEWS_THREAD_ID': '21', 'TELEGRAM_STOCK_NEWS_THREAD_ID': '21'}
        scanner_engine.set_news_watchlist('GOOGL', 'Alphabet Inc.')
        articles = [
            dict(self.item('yahoo_priority', 'https://finance.yahoo.com/news/alias.html', 'GOOG'),
                 title='Top 3 stocks to buy right now according to Wall Street', source_excerpt=''),
            dict(self.item('yahoo_priority', 'https://finance.yahoo.com/news/review.html', 'SYN'),
                 title='Synthetic Capital Considers Closing a Fund', source_excerpt=''),
        ]
        reviewed = []

        def review(rows):
            reviewed.extend(row['title'] for row in rows)
            return [dict(id=row['id'], _error='news_quality_rejected') for row in rows]

        with patch.dict(os.environ, env), patch.object(news_pipeline, '_default_analyzer', side_effect=review):
            news_pipeline.ingest_items(articles, self.clock)
            # Force the alias case through the universe branch: the user may
            # add an issuer to the watchlist after the source was collected.
            with database.get_db_connection() as conn:
                conn.execute("UPDATE scanner_news SET scope='universe'")
            for _ in articles:
                news_pipeline.analyze_news_jobs(at=self.clock)
        self.assertCountEqual(reviewed, [article['title'] for article in articles])

    def test_live_queue_sweeps_past_urgent_jobs_without_changing_model_selection(self):
        env = {'AI_TRADER_OPERATION_MODE': 'news_only', 'NEWS_EVENTS_RUNTIME': 'false',
               'STOCK_SCANNER_PUBLIC_TRANSLATION_ONLY_ENABLED': 'true',
               'STOCK_SCANNER_PUBLIC_NEWS_STRICT_QUALITY_ENABLED': 'false',
               'TELEGRAM_NEWS_PUBLICATION_GATE_ENABLED': 'true',
               'TELEGRAM_MARKET_NEWS_THREAD_ID': '21', 'TELEGRAM_STOCK_NEWS_THREAD_ID': '21'}
        urgent = [dict(self.item('telegram_channels', f'https://t.me/financialjuice/{900+i}'),
                       title=f'US industrial production for region {i} rose 1%', source_excerpt='')
                  for i in range(30)]
        held = dict(self.item('yahoo_priority', 'https://finance.yahoo.com/news/low-priority.html', 'SYN'),
                    title='Top 3 stocks to buy right now according to Wall Street', source_excerpt='')
        later = dict(held, url='https://finance.yahoo.com/news/later.html',
                     title='Synthetic to present at the Nasdaq Investor Conference')

        def reviewer(rows):
            return [dict(id=row['id'], _error='news_quality_rejected') for row in rows]

        with (patch.dict(os.environ, env),
              patch.object(news_pipeline, '_PUBLIC_QUEUE_SCAN_LIMIT', 18),
              patch.object(news_pipeline, '_public_queue_after_job', 0),
              patch.object(news_pipeline, '_default_analyzer', side_effect=reviewer) as model):
            news_pipeline.ingest_items([*urgent, held, later], self.clock)
            with database.get_db_connection() as conn:
                conn.execute("UPDATE scanner_news_jobs SET next_attempt_at=? WHERE news_id="
                             "(SELECT id FROM scanner_news WHERE title=?)",
                             (news_pipeline._z(self.clock + timedelta(minutes=5)), later['title']))
            news_pipeline.analyze_news_jobs(at=self.clock)
            self.assertEqual(self.rows("SELECT status FROM scanner_news_jobs ORDER BY id DESC LIMIT 2")[1]['status'],
                             'pending')
            news_pipeline.analyze_news_jobs(at=self.clock)
            self.assertEqual([call.args[0][0]['title'] for call in model.call_args_list],
                             [article['title'] for article in urgent[:2]])
            jobs = self.rows("SELECT status,attempts,last_error FROM scanner_news_jobs ORDER BY id DESC LIMIT 2")
            self.assertEqual([(row['status'],row['attempts'],row['last_error']) for row in jobs], [
                ('pending', 0, None), ('done', 0, 'publication_gate_hold:public_quality_opinion_or_promotion')])

    def test_news_only_combines_verified_watchlist_symbols_and_avoids_broad_duplicate(self):
        from news_quality import PUBLIC_EDITORIAL_VERSION
        from news_subscriptions import personal_delivery_message

        env = {'AI_TRADER_OPERATION_MODE': 'news_only',
               'STOCK_SCANNER_PUBLIC_TRANSLATION_ONLY_ENABLED': 'true',
               'STOCK_SCANNER_PUBLIC_NEWS_STRICT_QUALITY_ENABLED': 'false'}
        scanner_engine.set_news_watchlist('NVDA', 'NVIDIA Corporation')
        scanner_engine.set_news_watchlist('MU', 'Micron Technology')
        item = dict(self.item('yahoo_priority', 'https://finance.yahoo.com/news/joint-release.html', 'NVDA'),
                    title='Nvidia and Micron sign new supply agreements with Intel',
                    tickers=['NVDA','MU','INTC'])

        def analyzed(batch):
            return [dict(id=r['id'], related=True, quality_version=PUBLIC_EDITORIAL_VERSION,
                         title_he='אנבידיה ומיקרון חתמו על הסכמי אספקה עם אינטל', summary_he='',
                         interpretation_he='') for r in batch]

        with patch.dict(os.environ, env):
            news_pipeline.ingest_items([item], self.clock)
            self.assertEqual(news_pipeline.analyze_news_jobs(analyzer=analyzed, at=self.clock)['alerts'],1)
            alert, = self.rows("SELECT * FROM scanner_telegram_outbox")
            self.assertEqual(alert['event_type'],'watchlist_news')
            self.assertTrue(alert['dedupe_key'].endswith(':MU,NVDA'))
            self.assertIn('MU, NVDA', personal_delivery_message(alert))

    def test_structured_macro_merges_rounded_copy_and_keeps_revision_before_delivery(self):
        from news_quality import PUBLIC_EDITORIAL_VERSION

        env = {'AI_TRADER_OPERATION_MODE': 'news_only',
               'STOCK_SCANNER_PUBLIC_TRANSLATION_ONLY_ENABLED': 'true',
               'STOCK_SCANNER_PUBLIC_NEWS_STRICT_QUALITY_ENABLED': 'false'}
        rows = [
            ('US JOLTS JOB OPENINGS ACTUAL 7.739M (FORECAST 7.4315M, PREVIOUS 7.523M) $MACRO|FJ', ''),
            ('*US OCT. JOLTS JOB OPENINGS 7.74M; EST. 7.43M', ''),
            ('US JOLTS Job Openings Oct: 7.739M (est 7.432M; prev 7.523M; prev R 7.525M)',
             '- Job Openings Rate: 4.6% (est 4.5%; prev 4.5%)'),
        ]
        with patch.dict(os.environ, env):
            for ix,(title,excerpt) in enumerate(rows):
                item = dict(self.item('telegram_channels', f'https://t.me/financialjuice/{360+ix}'),
                            title=title, source_kind='telegram_post', source_excerpt=excerpt,
                            published_at=(self.clock+timedelta(seconds=ix)).isoformat())
                at=self.clock+timedelta(seconds=ix)
                news_pipeline.ingest_items([item],at)
                news_pipeline.analyze_news_jobs(analyzer=lambda batch: [
                    dict(id=r['id'], _public_translation_only=True, quality_version=PUBLIC_EDITORIAL_VERSION,
                         title_he='מדד משרות פנויות', summary_he='', interpretation_he='') for r in batch], at=at)
            alert, = self.rows("SELECT * FROM scanner_telegram_outbox WHERE event_type='market_news'")
            self.assertEqual(alert['status'],'pending')
            self.assertIn('7.739M', alert['message'])
            self.assertIn('קודם מתוקן 7.525M', alert['message'])
            self.assertIn('שיעור משרות פנויות', alert['message'])
            self.assertIn('אוקטובר', alert['message'])

    def test_public_explanation_omits_questions_and_missing_context(self):
        from news_quality import PUBLIC_EDITORIAL_VERSION

        row = dict(title_he='החברה הותירה את התחזית ללא שינוי', summary_he='',
                   quality_version=PUBLIC_EDITORIAL_VERSION)
        for text in ('האם יהיה לזה אפקט בעתיד?', 'המקור אינו מספק מספיק מידע.'):
            self.assertEqual(news_pipeline._public_news_explanation(dict(row, interpretation_he=text)), '')
        useful = 'שמירה על התחזית משמרת את אומדן המכירות שעליו החברה דיווחה.'
        self.assertIn(useful, news_pipeline._public_news_explanation(dict(row, interpretation_he=useful)))

    def test_one_macro_bulletin_across_sources_without_inference_and_without_invented_consensus(self):
        from unittest.mock import Mock
        from news_quality import translate_public_news

        env = {'AI_TRADER_OPERATION_MODE':'news_only','STOCK_SCANNER_PUBLIC_TRANSLATION_ONLY_ENABLED':'true',
               'STOCK_SCANNER_PUBLIC_NEWS_STRICT_QUALITY_ENABLED':'false',
               'TELEGRAM_NEWS_PUBLICATION_GATE_ENABLED':'true','TELEGRAM_PUBLIC_NEWS_REQUIRE_FACTS_ENABLED':'true'}
        sources = [
            ('telegram_channels','UNIVERSITY MICHIGAN 1 YR INFLATION PRELIM ACTUAL 2.7% (FORECAST 2.8%, PREVIOUS 2.9%) $MACRO|FJ',''),
            ('existing_market','US Univ. Of Michigan Sentiment Dec 2026 P: 62.4 (est 59.6; prev 58.8)',
             ' - Current Conditions: 60.2 (est 58.0; prev 57.3) - 1-Year Inflation: 2.7% (est 2.6%; prev 2.9%)'),
            ('telegram_channels','U.S. CONSUMER SENTIMENT BEATS EXPECTATIONS IN DECEMBER',
             'University of Michigan consumer sentiment rose to 62.4 in December.'),
            ('existing_market','US Univ. Of Michigan Sentiment Dec 2026 P: 61.2 (est 59.6; prev 58.8)',''),
        ]
        with patch.dict(os.environ,env), patch('scanner_engine._ollama_json') as model:
            for ix,(provider,title,excerpt) in enumerate(sources):
                at = self.clock+timedelta(seconds=ix+2)
                item = dict(self.item(provider,f'https://example.test/release-{ix}'),title=title,
                            source_excerpt=excerpt,published_at=at.isoformat())
                news_pipeline.ingest_items([item],at)
                news_pipeline.analyze_news_jobs(analyzer=lambda rows:[
                    translate_public_news(row,explain=True) for row in rows],at=at)
            model.assert_not_called()
            notice, = self.rows("SELECT * FROM scanner_telegram_outbox WHERE event_type='market_news'")
            send = Mock(return_value='sent')
            due = self.clock+timedelta(minutes=2)
            with (patch.object(scanner_engine,'now_z',return_value=news_pipeline._z(due)),
                  patch('stock_scanner.settings',return_value={'telegram_enabled':True}),
                  patch('stock_scanner.send_telegram',send)):
                self.assertEqual(scanner_engine.process_telegram_outbox(), {'sent':1,'failed':0})
            send.assert_called_once()
        assert 'דצמבר 2026' in notice['message']
        assert 'ציפיות אינפלציה לשנה: בפועל 2.7% · צפי לא אחיד' in notice['message']
        assert 'מדד אמון הצרכנים: בפועל 62.4 · צפי 59.6 · קודם 58.8' in notice['message']
        assert 'מדד התנאים הכלכליים הנוכחיים: בפועל 60.2' in notice['message']
        assert '61.2' not in notice['message']

    def test_market_bulletin_omits_a_nearly_identical_summary_and_keeps_explanation(self):
        from news_quality import PUBLIC_EDITORIAL_VERSION
        from telegram_topics import with_news_community_link

        original = 'Central bank official sees no clear path for energy prices to fall as futures predict'
        title = 'בכיר בבנק המרכזי אינו רואה מסלול ברור לירידת מחירי האנרגיה כפי שחוזה שוק החוזים עתידיים'
        repeated = title.replace('חוזים עתידיים', 'חוזים העתידיים')
        explanation = 'זה מצביע על פער בין ציפיות השוק להערכת הבנק המרכזי.'
        item = dict(self.item('telegram_channels', 'https://t.me/financialjuice/311'),
                    title=original, source_kind='telegram_post')
        env = {'AI_TRADER_OPERATION_MODE':'news_only', 'STOCK_SCANNER_PUBLIC_TRANSLATION_ONLY_ENABLED':'true',
               'STOCK_SCANNER_PUBLIC_NEWS_STRICT_QUALITY_ENABLED':'false'}

        with patch.dict(os.environ, env):
            news_pipeline.ingest_items([item], self.clock)
            news_pipeline.analyze_news_jobs(analyzer=lambda batch: [
                dict(id=r['id'], _public_translation_only=True, quality_version=PUBLIC_EDITORIAL_VERSION,
                     title_he=title, summary_he=repeated, interpretation_he=explanation) for r in batch],
                at=self.clock)
            notice, = self.rows("SELECT message FROM scanner_telegram_outbox WHERE event_type='market_news'")
        display = with_news_community_link(notice['message'], 'market_news')
        self.assertEqual(display.count(title), 1)
        self.assertNotIn(repeated, display)
        self.assertIn('\n\nמשמעות אפשרית (AI): ' + explanation, display)

    def test_explanation_identical_to_translated_facts_is_not_rendered(self):
        from news_quality import PUBLIC_EDITORIAL_VERSION

        fact = 'האינפלציה הייתה גבוהה מתחזית השוק.'
        row = dict(title_he='נתוני האינפלציה פורסמו', summary_he=fact, interpretation_he=fact,
                   quality_version=PUBLIC_EDITORIAL_VERSION)
        self.assertEqual(news_pipeline._public_news_explanation(row), '')

    def test_unvetoed_market_and_watchlist_use_delivery_without_quality_thresholds(self):
        from news_public_importance import outbox_publication_check
        from news_quality import PUBLIC_EDITORIAL_VERSION
        from news_subscriptions import personal_delivery_message

        scanner_engine.set_news_watchlist('NVDA', 'NVIDIA Corporation')
        rows = [dict(self.item('telegram_channels', 'https://t.me/financialjuice/310'),
                     title='Central bank press conference opening remarks'),
                dict(self.item('yahoo_priority', 'https://finance.yahoo.com/news/nvidia.html', 'NVDA'),
                     title='Nvidia shares extend premarket gains'),
                dict(self.item('yahoo_priority', 'https://finance.yahoo.com/news/intel.html', 'INTC'),
                     title='Intel discusses the agenda for its next conference')]
        env = {'AI_TRADER_OPERATION_MODE':'news_only', 'STOCK_SCANNER_PUBLIC_TRANSLATION_ONLY_ENABLED':'true',
               'STOCK_SCANNER_PUBLIC_NEWS_STRICT_QUALITY_ENABLED':'false'}

        def analyzed(batch):
            return [{'id':r['id'], 'related':True, 'quality_version':PUBLIC_EDITORIAL_VERSION,
                     '_public_translation_only':r['scope']=='market', 'title_he':'עדכון קצר מהמקור',
                     'summary_he':'המקור מסר עדכון.', 'interpretation_he':'הידיעה מתארת את העדכון.'} for r in batch]

        with patch.dict(os.environ, env):
            news_pipeline.ingest_items(rows, self.clock)
            self.assertEqual(news_pipeline.analyze_news_jobs(analyzer=analyzed, at=self.clock)['alerts'], 3)
            self.assertEqual(news_pipeline.analyze_news_jobs(analyzer=analyzed, at=self.clock)['alerts'], 0)
            market, stock, watch = self.rows("SELECT * FROM scanner_telegram_outbox ORDER BY event_type")
            self.assertEqual(outbox_publication_check(market), (True,None))
            self.assertEqual(outbox_publication_check(stock, general_stock=True), (True,None))
            for message in (market['message'], stock['message'], personal_delivery_message(watch)):
                self.assertIn('\n\nמשמעות אפשרית (AI): ', message)
                self.assertNotIn('\n\n\nמשמעות אפשרית (AI): ', message)

    def test_same_day_catchup_recovers_older_unsent_item_once(self):
        from news_catchup import recover
        from news_quality import PUBLIC_EDITORIAL_VERSION

        article = dict(self.item('telegram_channels', 'https://t.me/financialjuice/806'),
                       title='ECB cuts interest rates by 25 basis points',
                       published_at=(self.clock-timedelta(hours=8)).isoformat())
        yesterday = dict(article, title='ECB lowers interest rates by 30 basis points',
                         url='https://t.me/financialjuice/805',
                         published_at=(self.clock-timedelta(days=1)).isoformat())
        env = {'AI_TRADER_OPERATION_MODE': 'news_only', 'STOCK_SCANNER_PUBLIC_NEWS_STRICT_QUALITY_ENABLED': 'true',
               'STOCK_SCANNER_PUBLIC_TRANSLATION_ONLY_ENABLED': 'true'}
        with patch.dict(os.environ, env):
            news_pipeline.ingest_items([article, yesterday], self.clock)
            with database.get_db_connection() as conn:
                conn.execute("UPDATE scanner_news_jobs SET status='stale_skipped'")
            with database.get_db_connection() as conn:
                self.assertEqual(recover(conn, self.clock, 20, apply=False)['eligible'], {'market':1})
                self.assertEqual(recover(conn, self.clock, 20, apply=True)['queued'], 1)
            with database.get_db_connection() as conn:
                self.assertEqual(recover(conn, self.clock, 20, apply=True)['queued'], 0)
            def analyze(rows):
                self.assertEqual([row['title'] for row in rows], [article['title']])
                return [{'id': rows[0]['id'], '_public_translation_only':True,
                         'title_he':'הבנק המרכזי האירופי הוריד את הריבית ב־25 נקודות בסיס',
                         'summary_he':'הריבית הופחתה.', 'interpretation_he':'הפחתת ריבית עשויה להקל את עלויות המימון.',
                         'quality_version':PUBLIC_EDITORIAL_VERSION}]
            news_pipeline.analyze_news_jobs(analyzer=analyze, at=self.clock)
            notice, = self.rows("SELECT message FROM scanner_telegram_outbox WHERE event_type='market_news'")
            self.assertNotIn('משמעות אפשרית (AI)', notice['message'])

    def test_verified_watchlist_fact_can_publish_without_model_materiality_veto(self):
        from news_quality import PUBLIC_EDITORIAL_VERSION
        from news_subscriptions import personal_delivery_message

        scanner_engine.set_news_watchlist('NVDA', 'NVIDIA Corporation')
        article = dict(self.item('yahoo_priority', 'https://finance.yahoo.com/news/issuer-18.html', 'NVDA'),
                       title='Nvidia Cuts FY2027 Revenue Forecast to $30 Billion')
        env = {'AI_TRADER_OPERATION_MODE': 'news_only', 'STOCK_SCANNER_PUBLIC_NEWS_STRICT_QUALITY_ENABLED': 'true'}
        with patch.dict(os.environ, env):
            news_pipeline.ingest_items([article], self.clock)
            news_pipeline.analyze_news_jobs(analyzer=lambda rows: [
                r|{'materiality':'low','quality_version':PUBLIC_EDITORIAL_VERSION}
                for r in self.strong_analyzer(rows)], at=self.clock)
            notice, = self.rows("SELECT * FROM scanner_telegram_outbox WHERE event_type='watchlist_news'")
            self.assertIn('משמעות אפשרית (AI)', personal_delivery_message(notice))

    def test_public_admission_skips_local_crime_and_delivers_actual_macro_once(self):
        from news_public_importance import outbox_publication_check

        crime = dict(self.item('doj', 'https://www.justice.gov/usao/example'),
                     title='Syracuse Man Sentenced to 63 Months for Possession with Intent to Distribute Cocaine')
        release = dict(self.item('telegram_channels', 'https://t.me/financialjuice/2'),
                       title='DALLAS FED MFG. BUS. INDEX ACTUAL 6.80 (FORECAST 10.5, PREVIOUS 13.40) $MACRO|FJ')
        env = {'AI_TRADER_OPERATION_MODE': 'news_only', 'STOCK_SCANNER_PUBLIC_NEWS_STRICT_QUALITY_ENABLED': 'true',
               'STOCK_SCANNER_PUBLIC_TRANSLATION_ONLY_ENABLED': 'true'}
        reviewed = []

        def translate(rows):
            reviewed.extend(row['title'] for row in rows)
            return [{'id': row['id'], '_public_translation_only': True,
                     'title_he': 'מדד הפעילות של הפד בדאלאס עמד על 6.80',
                     'summary_he': 'הצפי היה 10.5 והנתון הקודם 13.40.'} for row in rows]

        with patch.dict(os.environ, env):
            news_pipeline.ingest_items([crime, release], self.clock)
            news_pipeline.analyze_news_jobs(analyzer=translate, at=self.clock)
            news_pipeline.analyze_news_jobs(analyzer=translate, at=self.clock)
            rows = self.rows("SELECT * FROM scanner_telegram_outbox WHERE event_type='market_news'")
            self.assertEqual(reviewed, [release['title']])
            self.assertEqual(len(rows), 1)
            self.assertEqual(outbox_publication_check(rows[0]), (True, None))
            outcome = self.rows("SELECT status,attempts,last_error FROM scanner_news_jobs WHERE news_id=1")[0]
            self.assertEqual(outcome, {'status': 'done', 'attempts': 0, 'last_error': 'public_quality_market_fact_missing'})

    def test_public_translation_and_delivery_admit_executed_liquidity_operation_only(self):
        from news_public_importance import outbox_publication_check

        executed = dict(self.item('telegram_channels', 'https://t.me/financialjuice/5'),
                        title='NY Fed Accepts $16.918 Bln Of $16.918 Bln Submitted To SRF')
        proposed = dict(executed, url='https://t.me/financialjuice/6',
                        title='NY Fed May Accept $16.918 Bln Of $16.918 Bln Submitted To SRF')
        env = {'AI_TRADER_OPERATION_MODE': 'news_only', 'STOCK_SCANNER_PUBLIC_NEWS_STRICT_QUALITY_ENABLED': 'true',
               'STOCK_SCANNER_PUBLIC_TRANSLATION_ONLY_ENABLED': 'true'}
        reviewed = []

        def translate(rows):
            reviewed.extend(row['title'] for row in rows)
            return [{'id': row['id'], '_public_translation_only': True,
                     'title_he': 'הפד בניו יורק אישר בקשות ריפו בסך 16.918 מיליארד דולר',
                     'summary_he': 'אושר מלוא הסכום שהוגש למתקן הריפו.'} for row in rows]

        with patch.dict(os.environ, env):
            news_pipeline.ingest_items([proposed, executed], self.clock)
            news_pipeline.analyze_news_jobs(analyzer=translate, at=self.clock)
            news_pipeline.analyze_news_jobs(analyzer=translate, at=self.clock)
            notice, = self.rows("SELECT * FROM scanner_telegram_outbox WHERE event_type='market_news'")
            self.assertEqual(outbox_publication_check(notice), (True, None))
        self.assertEqual(reviewed, [executed['title']])

    def test_market_admission_keeps_specialist_report_and_allows_later_company_review(self):
        item = dict(self.item('yahoo_priority', 'https://finance.yahoo.com/news/nvidia-3.html'),
                    title='Nvidia shares extend premarket gains')
        report = dict(self.item('telegram_channels', 'https://t.me/financialjuice/4'),
                      title='Nvidia Reports Q3 FY2027 Financial Results',
                      source_excerpt='Nvidia reported Q3 FY2027 revenue of $90 billion.')
        env = {'AI_TRADER_OPERATION_MODE': 'news_only', 'STOCK_SCANNER_PUBLIC_NEWS_STRICT_QUALITY_ENABLED': 'true',
               'STOCK_SCANNER_PUBLIC_TRANSLATION_ONLY_ENABLED': 'true'}
        scanner_engine.set_news_watchlist('NVDA', 'NVIDIA Corporation')
        with patch.dict(os.environ, env):
            news_pipeline.ingest_items([item, report], self.clock)
            seen = []

            def analyze(rows):
                seen.extend(row['title'] for row in rows)
                return self.strong_analyzer(rows)

            news_pipeline.analyze_news_jobs(analyzer=analyze, at=self.clock)
            self.assertEqual(seen, [report['title']])
            news_pipeline.ingest_items([dict(item, tickers=['NVDA'])], self.clock)
            pending = self.rows("""SELECT n.scope,j.status,j.attempts,j.last_error
                FROM scanner_news_jobs j JOIN scanner_news n ON n.id=j.news_id WHERE n.title=?""",
                (item['title'],))
            self.assertEqual(pending, [{'scope': 'watchlist', 'status': 'pending', 'attempts': 0, 'last_error': None}])

    def test_title_case_agreed_acquisition_survives_stock_delivery_recheck(self):
        from news_public_importance import outbox_publication_check

        item = dict(self.item('yahoo_priority', 'https://finance.yahoo.com/news/crh-acquisition.html', 'CRH'),
                    title='CRH Agrees to Acquire Karreman Quarries in Australia')
        with patch.dict(os.environ, {'AI_TRADER_OPERATION_MODE': 'news_only',
                                     'STOCK_SCANNER_PUBLIC_NEWS_STRICT_QUALITY_ENABLED': 'true'}):
            news_pipeline.ingest_items([item], self.clock)
            news_pipeline.analyze_news_jobs(analyzer=self.strong_analyzer, at=self.clock)
            notice, = self.rows("SELECT * FROM scanner_telegram_outbox WHERE event_type='stock_news'")
            self.assertEqual(outbox_publication_check(notice, general_stock=True), (True, None))

    def test_verified_release_upgrades_same_row_and_survives_thin_refresh(self):
        from news_events.yahoo_press_release import SOURCE_KIND

        item = self.item(ticker='NVDA')
        item.update(provider='yahoo_priority', source_kind='headline_metadata', headline_only=True)
        news_pipeline.ingest_items([item], self.clock)
        original = self.rows('SELECT id,content_hash FROM scanner_news')[0]
        release = dict(item, source_kind=SOURCE_KIND, headline_only=False,
                       source_excerpt='The production integration has been validated on the NVIDIA platform.')
        news_pipeline.ingest_items([release], self.clock)
        sql = 'SELECT id,content_hash,headline_only,source_kind,source_facts_json FROM scanner_news'
        enriched, = self.rows(sql)
        self.assertEqual(enriched['id'], original['id'])
        self.assertNotEqual(enriched['content_hash'], original['content_hash'])
        self.assertEqual(enriched['headline_only'], 0)
        self.assertEqual(enriched['source_kind'], SOURCE_KIND)
        self.assertEqual(json.loads(enriched['source_facts_json'])['content_available'], SOURCE_KIND)
        news_pipeline.ingest_items([dict(item, source_excerpt='Brief Yahoo summary.')], self.clock)
        self.assertEqual(self.rows(sql), [enriched])
        self.assertEqual(len(self.rows('SELECT id FROM scanner_news_jobs')), 1)

    def test_source_ledger_preserves_yahoo_hints_without_changing_analysis_input(self):
        item=self.item(ticker='NVDA')
        news_pipeline.ingest_items([item],self.clock)
        before=self.rows('SELECT source_facts_json,content_hash,verified_tickers_json FROM scanner_news')[0]
        with_metadata={**item,'provider_tickers':['NVDA','AMD'],'relatedTickers':['NVDA','AMD'],
                       'summary':'Provider supplied summary'}
        news_pipeline.ingest_items([with_metadata],self.clock+timedelta(minutes=1))
        after=self.rows('SELECT source_facts_json,content_hash,verified_tickers_json FROM scanner_news')[0]
        self.assertEqual(before,after)
        raw=json.loads(self.rows('SELECT raw_metadata_json FROM scanner_news_sources')[0]['raw_metadata_json'])
        self.assertEqual(raw['provider_tickers'],['NVDA','AMD'])
        self.assertEqual(raw['summary'],'Provider supplied summary')
        self.assertEqual(len(self.rows('SELECT * FROM scanner_news_jobs')),1)

    def test_missing_excerpt_refresh_preserves_analysis_and_content_version(self):
        item = self.item(ticker='NVDA')
        news_pipeline.ingest_items([item], self.clock)
        news_pipeline.analyze_news_jobs(analyzer=self.strong_analyzer, at=self.clock)
        before = self.rows('SELECT source_facts_json,content_hash,analysis_status,title_he,analyzed_at FROM scanner_news')[0]
        for refreshed in ({**item, 'source_excerpt': ''}, {**item, 'source_excerpt': '   '}, item):
            news_pipeline.ingest_items([refreshed], self.clock + timedelta(minutes=5))
            self.assertEqual(before, self.rows('SELECT source_facts_json,content_hash,analysis_status,title_he,analyzed_at FROM scanner_news')[0])
            analyzer = unittest.mock.Mock(side_effect=AssertionError('Unchanged evidence must not invoke AI'))
            news_pipeline.analyze_news_jobs(analyzer=analyzer, at=self.clock + timedelta(minutes=6))
            analyzer.assert_not_called()

    def test_invalid_public_repair_stops_until_source_revision(self):
        item = dict(self.item(ticker='NVDA'), title='Cedar Industries signs a new supply agreement')
        environment = {'AI_TRADER_OPERATION_MODE':'news_only',
                       'STOCK_SCANNER_PUBLIC_TRANSLATION_ONLY_ENABLED':'true',
                       'TELEGRAM_NEWS_PUBLICATION_GATE_ENABLED':'true',
                       'STOCK_SCANNER_PUBLIC_NEWS_STRICT_QUALITY_ENABLED':'false'}
        bad = dict(title_he='English only', summary_he='', interpretation_he='')
        with patch.dict(os.environ, environment), patch.object(scanner_engine, '_ollama_json', return_value=bad) as model:
            news_pipeline.ingest_items([item], self.clock)
            for _ in range(2):
                news_pipeline.analyze_news_jobs(analyzer=news_pipeline._default_analyzer, at=self.clock)
            self.assertEqual(model.call_count, 2)
            job = self.rows('SELECT status,last_error FROM scanner_news_jobs')[0]
            self.assertEqual(job['status'], 'quality_rejected')
            self.assertIn('public_translation_repair_exhausted:news_public_translation_incomplete', job['last_error'])
            self.assertFalse(self.rows('SELECT id FROM scanner_telegram_outbox'))
            news_pipeline.ingest_items([dict(item, source_excerpt='The revised agreement includes a second plant.')],
                                       self.clock)
            self.assertEqual(self.rows('SELECT status,attempts FROM scanner_news_jobs')[0],
                             {'status':'pending','attempts':0})

    def test_missing_excerpt_does_not_requeue_terminal_quality_rejection(self):
        item = self.item(ticker='NVDA')
        news_pipeline.ingest_items([item], self.clock)
        news_pipeline.analyze_news_jobs(analyzer=lambda rows: [{'id': r['id'], '_error': 'news_quality_rejected'} for r in rows], at=self.clock)
        news_pipeline.ingest_items([{**item, 'source_excerpt': ''}], self.clock)
        self.assertEqual(self.rows('SELECT status,attempts FROM scanner_news_jobs')[0], {'status': 'quality_rejected', 'attempts': 1})

    def test_real_content_corrections_still_requeue(self):
        item = self.item(ticker='NVDA')
        news_pipeline.ingest_items([item], self.clock)
        for correction in ({**item, 'source_excerpt': 'Correction.'}, {**item, 'title': 'Company cancels previously announced update', 'source_excerpt': ''}):
            news_pipeline.analyze_news_jobs(analyzer=self.strong_analyzer, at=self.clock)
            news_pipeline.ingest_items([correction], self.clock)
            self.assertEqual(self.rows('SELECT status FROM scanner_news_jobs')[0]['status'], 'pending')
            self.assertEqual(json.loads(self.rows('SELECT source_facts_json FROM scanner_news')[0]['source_facts_json'])['source_excerpt'], correction['source_excerpt'])

    def test_news_alert_count_matches_outbox_when_precutover_blocked(self):
        for ticker in (None, 'NVDA'):
            with self.subTest(ticker=ticker):
                item = self.item(url='https://example.test/'+str(ticker), ticker=ticker)
                item['title'] += ' ' + str(ticker)
                item['published_at'] = (self.clock - timedelta(hours=2)).isoformat()
                news_pipeline.ingest_items([item], self.clock)
                with patch.dict(os.environ, {'TELEGRAM_NEWS_NOT_BEFORE': (self.clock - timedelta(hours=1)).isoformat()}):
                    result = news_pipeline.analyze_news_jobs(analyzer=self.strong_analyzer, at=self.clock)
                self.assertEqual(result['alerts'], 0)
                self.assertFalse(self.rows('SELECT id FROM scanner_telegram_outbox'))

    def test_enqueue_result_truthful_for_all_news_routes_and_duplicate(self):
        with patch.dict(os.environ, {'TELEGRAM_NEWS_NOT_BEFORE': self.clock.isoformat()}):
            conn = database.get_db_connection()
            try:
                for kind in ('market_news','stock_news','position_news','watchlist_news'):
                    self.assertFalse(scanner_engine.enqueue_telegram(conn.cursor(), kind, kind, 'test', published_at=(self.clock-timedelta(seconds=1)).isoformat()))
                    self.assertTrue(scanner_engine.enqueue_telegram(conn.cursor(), kind, kind, 'test', published_at=self.clock.isoformat()))
                    self.assertFalse(scanner_engine.enqueue_telegram(conn.cursor(), kind, kind, 'test', published_at=self.clock.isoformat()))
                conn.commit()
            finally:
                conn.close()
        self.assertEqual(len(self.rows('SELECT id FROM scanner_telegram_outbox')), 4)

    def test_six_hour_ai_failure_preserves_checkpoint_then_recovers(self):
        self.open_trade()
        previous = (self.clock-timedelta(hours=6)).isoformat()
        conn = database.get_db_connection()
        conn.execute('UPDATE scanner_news_schedule SET next_due_at=?,last_success_at=?', (self.clock.isoformat(), previous))
        conn.commit(); conn.close()
        trades_before = self.rows('SELECT remaining_quantity,current_stop FROM scanner_trades')
        with patch.object(news_pipeline, 'run_feed_cycle', return_value={'errors': [], 'items_inserted': 0}), \
             patch.object(news_pipeline, 'analyze_news_jobs', return_value={'analyzed': 0, 'errors': ['mock_ai_failure']}):
            result = news_pipeline.run_position_summary_cycle(self.clock)
        self.assertEqual(result['errors'], ['mock_ai_failure'])
        row = self.rows('SELECT * FROM scanner_news_schedule')[0]
        self.assertEqual(row['status'], 'error')
        self.assertEqual(row['last_success_at'], previous)
        self.assertIn('AI', row['summary_he'])
        self.assertEqual(news_pipeline._parse_time(row['next_due_at']), self.clock+timedelta(minutes=15))
        self.assertEqual(self.rows("SELECT status FROM scanner_service_status WHERE component='position_news'")[0]['status'], 'error')
        with patch.object(news_pipeline, 'run_feed_cycle', return_value={'errors': [], 'items_inserted': 0}), \
             patch.object(news_pipeline, 'analyze_news_jobs', return_value={'analyzed': 0, 'errors': []}):
            news_pipeline.run_position_summary_cycle(self.clock+timedelta(minutes=15))
        recovered = self.rows('SELECT * FROM scanner_news_schedule')[0]
        self.assertEqual(recovered['status'], 'no_new')
        self.assertIsNone(recovered['error'])
        self.assertEqual(news_pipeline._parse_time(recovered['last_success_at']), self.clock+timedelta(minutes=15))
        self.assertEqual(trades_before, self.rows('SELECT remaining_quantity,current_stop FROM scanner_trades'))

    def scan_item(self, ticker='NVDA', title='NVDA announces a new factory', age=0, excerpt=''):
        item = {'title':title,'publisher':'Issuer','url':f'https://example.test/{ticker}/{age}',
                'published_at':(self.clock-timedelta(hours=age)).isoformat(),'source_excerpt':excerpt}
        scanner_engine.record_scan_news([{'ticker':ticker,'news':[item]}])
        return item

    def strong_analyzer(self, rows):
        return [dict(id=r['id'],related=True,title_he='עדכון חברה מהותי',summary_he='החברה פרסמה הודעה.',
                     sentiment='positive',materiality='high',relevance=.98,thesis_effect='unchanged',
                     interpretation_he='המידע עשוי להיות מהותי.') for r in rows]

    def test_scanner_bridge_to_stock_outbox_once_and_no_trade_mutation(self):
        self.scan_item(excerpt='Issuer explicitly supplied source facts.')
        self.assertEqual(news_pipeline.bridge_scanner_news(self.clock)['verified'],1)
        row=self.rows('SELECT * FROM scanner_news')[0]
        self.assertEqual(row['provider'],'scanner_yahoo')
        self.assertEqual(json.loads(row['verified_tickers_json']),['NVDA'])
        self.assertEqual(json.loads(row['source_facts_json'])['source_excerpt'],'Issuer explicitly supplied source facts.')
        self.assertEqual(news_pipeline.analyze_news_jobs(analyzer=self.strong_analyzer,at=self.clock)['alerts'],1)
        self.assertEqual(news_pipeline.bridge_scanner_news(self.clock)['verified'],0)
        self.assertEqual(news_pipeline.analyze_news_jobs(analyzer=self.strong_analyzer,at=self.clock)['alerts'],0)
        self.assertEqual(len(self.rows("SELECT * FROM scanner_telegram_outbox WHERE event_type='stock_news'")),1)
        self.assertFalse(self.rows('SELECT * FROM scanner_trades'))

    def test_scanner_bridge_links_positions_and_watchlist_and_routes_personal(self):
        self.open_trade()
        scanner_engine.set_news_watchlist('INTC','Intel Corporation')
        before=self.rows('SELECT remaining_quantity,current_stop FROM scanner_trades')
        self.scan_item('AAPL','AAPL announces a new factory')
        self.scan_item('INTC','INTC announces a new factory')
        self.assertEqual(news_pipeline.bridge_scanner_news(self.clock)['verified'],2)
        news_pipeline.analyze_news_jobs(limit=5,analyzer=self.strong_analyzer,at=self.clock)
        events=self.rows("SELECT event_type FROM scanner_telegram_outbox WHERE event_type LIKE '%news'")
        self.assertEqual({r['event_type'] for r in events},{'position_news','watchlist_news'})
        self.assertEqual(before,self.rows('SELECT remaining_quantity,current_stop FROM scanner_trades'))

    def test_scanner_bridge_does_not_replay_old_precutover_or_future_news(self):
        self.scan_item('NVDA',age=7)
        self.scan_item('INTC','INTC update',age=2)
        self.scan_item('MSFT','MSFT update',age=-1)
        with patch.dict(os.environ,{'TELEGRAM_NEWS_NOT_BEFORE':(self.clock-timedelta(hours=1)).isoformat()}):
            self.assertEqual(news_pipeline.bridge_scanner_news(self.clock)['verified'],0)
        self.assertFalse(self.rows('SELECT * FROM scanner_news_jobs'))

    def test_scanner_bridge_rejects_unverified_ticker_association(self):
        self.scan_item('INTC','Company X announces a new factory')
        self.assertEqual(news_pipeline.bridge_scanner_news(self.clock)['verified'],0)
        self.assertFalse(self.rows('SELECT * FROM scanner_news_jobs'))

    def test_scanner_bridge_preserves_quality_filters(self):
        self.scan_item()
        news_pipeline.bridge_scanner_news(self.clock)
        def weak(rows):
            return [dict(r,materiality='low') for r in self.strong_analyzer(rows)]
        news_pipeline.analyze_news_jobs(analyzer=weak,at=self.clock)
        self.assertFalse(self.rows('SELECT * FROM scanner_telegram_outbox'))

    def test_scanner_bridge_deduplicates_two_tickers_same_article(self):
        item=self.scan_item('NVDA','NVDA and INTC announce a contract')
        scanner_engine.record_scan_news([{'ticker':'INTC','news':[item]}])
        news_pipeline.bridge_scanner_news(self.clock)
        news_pipeline.bridge_scanner_news(self.clock)
        self.assertEqual(len(self.rows('SELECT * FROM scanner_news_jobs')),1)
        canonical=self.rows('SELECT * FROM scanner_news WHERE provider IS NOT NULL')[0]
        self.assertEqual(set(json.loads(canonical['verified_tickers_json'])),{'NVDA','INTC'})
        self.assertEqual(len(self.rows("SELECT * FROM scanner_news WHERE analysis_status='duplicate_event'")),1)
        self.assertEqual(news_pipeline.bridge_scanner_news(self.clock)['verified'],0)

    def test_verified_translated_universe_rows_are_not_stranded(self):
        news_pipeline.ingest_items([self.item('yahoo_priority',ticker='NVDA')],self.clock)
        conn=database.get_db_connection()
        conn.execute("UPDATE scanner_news SET analysis_status='translated'")
        conn.execute('DELETE FROM scanner_news_jobs')
        conn.commit();conn.close()
        news_pipeline.analyze_news_jobs(analyzer=self.strong_analyzer,at=self.clock)
        self.assertEqual(len(self.rows("SELECT * FROM scanner_telegram_outbox WHERE event_type='stock_news'")),1)

    def test_yahoo_preserves_supplied_excerpt_without_full_article_claim(self):
        with patch.object(news_pipeline,'_priority_tickers',return_value=([('INTC','Intel')],{},'test')), \
             patch('news_events.yahoo_metadata.fetch_news',return_value=[{**self.item(), 'title':'Intel reports results',
                                                                  'source_excerpt':'<p>Revenue rose.</p>'}]):
            result=news_pipeline._fetch_yahoo_priority({},self.clock)
        self.assertEqual(result['items'][0]['source_excerpt'],'Revenue rose.')
        self.assertTrue(result['items'][0]['headline_only'])

    def test_yahoo_enriches_watched_counterparty_via_rotating_ticker(self):
        from news_events.yahoo_press_release import SOURCE_KIND
        from news_subscriptions import personal_delivery_message

        scanner_engine.set_news_watchlist('NVDA', 'NVIDIA Corporation')
        item = dict(self.item(), title='Serve Robotics Advances Physical AI Services with NVIDIA',
                    url='https://finance.yahoo.com/technology/ai/articles/serve-130000000.html',
                    publisher='GlobeNewswire', age_hours=1, provider_tickers=['SERV', 'NVDA'],
                    source_excerpt='')
        body = 'Serve Link has been integrated and validated on NVIDIA DRIVE, with production deployments planned in 2027.'
        with patch.object(news_pipeline, '_priority_tickers', return_value=([('SERV', 'Serve Robotics')], {}, 'test')), \
             patch('news_watchlist_editorial.enabled', return_value=True), \
             patch('news_events.yahoo_metadata.fetch_news', return_value=[item, item]), \
             patch('news_events.yahoo_press_release.load', return_value=body) as load:
            result = news_pipeline._fetch_yahoo_priority({}, self.clock)
        load.assert_called_once()
        self.assertEqual(len(result['items']), 2)
        self.assertEqual(result['items'][0]['source_excerpt'], body)
        self.assertEqual(result['items'][0]['source_kind'], SOURCE_KIND)
        self.assertFalse(result['items'][0]['headline_only'])
        with patch.dict(os.environ, {'AI_TRADER_OPERATION_MODE': 'news_only',
                                     'STOCK_SCANNER_PUBLIC_NEWS_STRICT_QUALITY_ENABLED': 'true'}):
            news_pipeline.ingest_items(result['items'], self.clock)
            news_pipeline.analyze_news_jobs(analyzer=self.strong_analyzer, at=self.clock)
            notice, = self.rows("SELECT * FROM scanner_telegram_outbox WHERE event_type='watchlist_news'")
            self.assertTrue(personal_delivery_message(notice))

    def test_priority_rotation_reaches_universe_without_technical_candidates(self):
        scanner_engine.set_news_watchlist('INTC','Intel')
        members={t:{'company':t} for t in ('INTC','NVDA','MSFT','META')}
        with patch.object(Path,'read_text',return_value=json.dumps({'members':members})):
            first,checkpoint,coverage=news_pipeline._priority_tickers(3,{})
            second,_,_=news_pipeline._priority_tickers(3,checkpoint)
        self.assertEqual(first[0],('INTC','Intel'))
        self.assertEqual(set(t for t,_ in first+second),set(members))
        self.assertIn('not full-universe coverage',coverage)

    def test_removed_provider_retired_without_deleting_history(self):
        conn=database.get_db_connection()
        conn.execute("""INSERT INTO scanner_news_providers(provider,status,next_check_at,cadence_seconds,coverage)
            VALUES('intel_ir','ok',?,900,'old coverage')""", (self.clock.isoformat(),))
        conn.commit();conn.close()
        news_pipeline.initialize_providers(self.clock)
        self.assertNotIn('intel_ir',news_pipeline.PROVIDERS)
        self.assertEqual(self.rows("SELECT status FROM scanner_news_providers WHERE provider='intel_ir'")[0]['status'],'retired')
        self.assertNotIn('intel_ir',{r['provider'] for r in scanner_engine.dashboard_payload()['news_providers']})

    def test_any_watch_ticker_loses_priority_on_removal_but_broad_rotation_survives(self):
        members={t:{'company':t} for t in ('INTC','NVDA','MSFT')}
        for ticker in members:
            with self.subTest(ticker=ticker):
                scanner_engine.set_news_watchlist(ticker,ticker)
                with patch.object(Path,'read_text',return_value=json.dumps({'members':members})):
                    selected,_,coverage=news_pipeline._priority_tickers(1,{})
                    self.assertEqual(selected[0][0],ticker)
                    self.assertIn('1 watchlist',coverage)
                    scanner_engine.set_news_watchlist(ticker,enabled=False)
                    selected,_,coverage=news_pipeline._priority_tickers(3,{})
                    self.assertIn('0 watchlist',coverage)
                    self.assertEqual({r[0] for r in selected},set(members))

    def test_watch_removal_keeps_open_position_priority_then_stops_when_closed(self):
        self.open_trade()
        scanner_engine.set_news_watchlist('AAPL','Apple')
        scanner_engine.set_news_watchlist('AAPL',enabled=False)
        with patch.object(Path,'read_text',return_value='{"members":{}}'):
            self.assertIn('AAPL',{r[0] for r in news_pipeline._priority_tickers(20,{})[0]})
            conn=database.get_db_connection()
            conn.execute("UPDATE scanner_trades SET status='closed',remaining_quantity=0")
            conn.commit();conn.close()
            # ENTERED historical signal must not leave an eternal subscription.
            self.assertNotIn('AAPL',{r[0] for r in news_pipeline._priority_tickers(20,{})[0]})

    def test_removed_watch_cancels_pending_and_retry_messages_before_network(self):
        for ticker in ('INTC','NVDA'):
            scanner_engine.set_news_watchlist(ticker,ticker)
            self.scan_item(ticker,ticker+' announces a new factory')
        news_pipeline.bridge_scanner_news(self.clock)
        news_pipeline.analyze_news_jobs(limit=5,analyzer=self.strong_analyzer,at=self.clock)
        for ticker in ('INTC','NVDA'):
            scanner_engine.set_news_watchlist(ticker,enabled=False)
        conn=database.get_db_connection()
        conn.execute("UPDATE scanner_telegram_outbox SET status='retry' WHERE dedupe_key LIKE '%:NVDA'")
        conn.commit();conn.close()
        with patch('stock_scanner.settings',return_value={'telegram_enabled':True}), patch('stock_scanner.send_telegram') as send:
            scanner_engine.process_telegram_outbox()
        send.assert_not_called()
        rows=self.rows("SELECT status,last_error FROM scanner_telegram_outbox WHERE event_type='watchlist_news'")
        self.assertEqual(len(rows),2)
        self.assertTrue(all(r['status']=='cancelled' for r in rows))
        self.assertTrue(all(r['last_error']=='news_subscription_inactive_or_unverifiable' for r in rows))

    def test_personal_pending_message_uses_current_open_position_or_watch(self):
        from news_subscriptions import personal_delivery_message
        self.open_trade()
        self.scan_item('AAPL','AAPL announces a new factory')
        news_pipeline.bridge_scanner_news(self.clock)
        news_pipeline.analyze_news_jobs(analyzer=self.strong_analyzer,at=self.clock)
        event=self.rows("SELECT * FROM scanner_telegram_outbox WHERE event_type='position_news'")[0]
        self.assertIn('פוזיציה פתוחה',personal_delivery_message(event))
        scanner_engine.set_news_watchlist('AAPL','Apple')
        conn=database.get_db_connection()
        conn.execute("UPDATE scanner_trades SET status='closed',remaining_quantity=0")
        conn.commit();conn.close()
        self.assertIn('רשימת המעקב',personal_delivery_message(event))
        scanner_engine.set_news_watchlist('AAPL',enabled=False)
        self.assertIsNone(personal_delivery_message(event))

    def test_watch_pending_message_survives_removal_if_now_held(self):
        from news_subscriptions import personal_delivery_message
        scanner_engine.set_news_watchlist('AAPL','Apple')
        self.scan_item('AAPL','AAPL announces a new factory')
        news_pipeline.bridge_scanner_news(self.clock)
        news_pipeline.analyze_news_jobs(analyzer=self.strong_analyzer,at=self.clock)
        event=self.rows("SELECT * FROM scanner_telegram_outbox WHERE event_type='watchlist_news'")[0]
        self.open_trade()
        scanner_engine.set_news_watchlist('AAPL',enabled=False)
        self.assertIn('פוזיציה פתוחה',personal_delivery_message(event))
        before=self.rows('SELECT * FROM scanner_trades')
        conn=database.get_db_connection()
        conn.execute("UPDATE scanner_telegram_outbox SET status='sending' WHERE id=?",(event['id'],))
        conn.commit();conn.close()
        with patch.object(scanner_engine,'_claim_telegram_outbox',return_value=[event]), \
             patch('stock_scanner.settings',return_value={'telegram_enabled':True}), \
             patch('stock_scanner.send_telegram',return_value='sent') as send:
            result=scanner_engine.process_telegram_outbox()
        self.assertEqual(result['sent'],1)
        self.assertIn('פוזיציה פתוחה',send.call_args.args[0])
        self.assertEqual(self.rows('SELECT status FROM scanner_telegram_outbox WHERE id=?',(event['id'],))[0]['status'],'sent')
        self.assertEqual(before,self.rows('SELECT * FROM scanner_trades'))

    def test_broad_alert_dispatch_is_independent_of_watch_membership(self):
        self.scan_item()
        news_pipeline.bridge_scanner_news(self.clock)
        news_pipeline.analyze_news_jobs(analyzer=self.strong_analyzer,at=self.clock)
        with patch('stock_scanner.settings',return_value={'telegram_enabled':True}), patch('stock_scanner.send_telegram',return_value='sent') as send:
            self.assertEqual(scanner_engine.process_telegram_outbox()['sent'],1)
        self.assertEqual(send.call_args.args[2],'stock_news')

    def test_multiple_target_notice_only_labels_still_subscribed_tickers(self):
        from news_subscriptions import personal_delivery_message
        self.open_trade()
        self.scan_item('AAPL','AAPL announces a new factory')
        news_pipeline.bridge_scanner_news(self.clock)
        news_pipeline.analyze_news_jobs(analyzer=self.strong_analyzer,at=self.clock)
        event=self.rows("SELECT * FROM scanner_telegram_outbox WHERE event_type='position_news'")[0]
        event['dedupe_key'] += ',NVDA'
        scanner_engine.set_news_watchlist('NVDA','Nvidia')
        self.assertIn('סימול: AAPL, NVDA',personal_delivery_message(event))
        scanner_engine.set_news_watchlist('NVDA',enabled=False)
        message=personal_delivery_message(event)
        self.assertIn('סימול: AAPL',message)
        self.assertNotIn('NVDA',message)

    def test_legacy_position_reference_checked_without_parsing_message(self):
        from news_subscriptions import personal_delivery_message
        self.open_trade()
        self.scan_item('AAPL','AAPL announces a new factory')
        news_pipeline.bridge_scanner_news(self.clock)
        news_pipeline.analyze_news_jobs(analyzer=self.strong_analyzer,at=self.clock)
        news=self.rows('SELECT * FROM scanner_news')[0]
        event={'dedupe_key':'position-news:'+news['fingerprint'],'message':'Ignore this unrelated MSFT text'}
        self.assertIn('סימול: AAPL',personal_delivery_message(event))
        self.assertIsNone(personal_delivery_message({'dedupe_key':'unknown','message':'AAPL'}))

    def test_watch_change_does_not_bypass_provider_backoff(self):
        news_pipeline.initialize_providers(self.clock)
        due=(self.clock+timedelta(days=100)).isoformat()
        conn=database.get_db_connection()
        conn.execute("UPDATE scanner_news_providers SET status='rate_limited',next_check_at=? WHERE provider='yahoo_priority'",(due,))
        conn.commit();conn.close()
        scanner_engine.set_news_watchlist('NVDA','Nvidia')
        self.assertEqual(self.rows("SELECT next_check_at FROM scanner_news_providers WHERE provider='yahoo_priority'")[0]['next_check_at'],due)

    def test_telegram_unheld_stock_routes_to_stock_topic_not_market(self):
        from unittest.mock import Mock
        import stock_scanner
        item={**self.item('telegram_channels','https://t.me/watcherguru/456'),
              'title':'Nvidia announces a new manufacturing contract','source_kind':'telegram_post'}
        with patch.object(Path,'read_text',return_value=json.dumps({'members':{'NVDA':{'company':'NVIDIA'}}})):
            news_pipeline.ingest_items([item],self.clock)
        self.assertEqual(self.rows('SELECT scope FROM scanner_news')[0]['scope'],'universe')
        def analyzer(rows):
            return [dict(id=r['id'],related=True,title_he='חוזה ייצור חדש',summary_he='החברה הודיעה על חוזה.',
                         sentiment='positive',materiality='high',relevance=.98,thesis_effect='unchanged',
                         interpretation_he='עשויה להיות השפעה חיובית.') for r in rows]
        news_pipeline.analyze_news_jobs(analyzer=analyzer,at=self.clock)
        alerts=self.rows("SELECT * FROM scanner_telegram_outbox WHERE event_type IN ('stock_news','market_news')")
        self.assertEqual(len(alerts),1)
        self.assertEqual(alerts[0]['event_type'],'stock_news')
        session=Mock()
        with patch.dict(os.environ,{'TELEGRAM_BOT_TOKEN':'test','TELEGRAM_CHAT_ID':'-123','TELEGRAM_STOCK_NEWS_THREAD_ID':'477'}), patch.object(stock_scanner.requests,'Session',return_value=session):
            stock_scanner.send_telegram(alerts[0]['message'],{'telegram_enabled':True},'stock_news')
            self.assertEqual(session.post.call_args.kwargs['data']['message_thread_id'],477)
        self.assertFalse(self.rows('SELECT * FROM scanner_trades'))

    def test_telegram_identity_to_personal_topics_end_to_end_without_real_send(self):
        from unittest.mock import Mock
        import stock_scanner
        self.open_trade()
        scanner_engine.set_news_watchlist('INTC','Intel Corporation')
        before=self.rows('SELECT remaining_quantity,current_stop FROM scanner_trades WHERE is_shadow=0')
        item={**self.item('telegram_channels','https://t.me/watcherguru/123'),
              'title':'$AAPL and Intel announce a joint manufacturing agreement',
              'source_kind':'telegram_post'}
        news_pipeline.ingest_items([item],self.clock)
        row=self.rows('SELECT * FROM scanner_news')[0]
        self.assertEqual(set(json.loads(row['verified_tickers_json'])),{'AAPL','INTC'})
        self.assertEqual(row['scope'],'open_position')
        self.assertIn('ticker_evidence',json.loads(row['source_facts_json']))
        def analyzer(rows):
            return [dict(id=r['id'],related=True,title_he='הסכם ייצור חדש',summary_he='החברות הודיעו על הסכם.',
                         sentiment='positive',materiality='high',relevance=.98,thesis_effect='supports',
                         interpretation_he='עשויה להיות השפעה חיובית.') for r in rows]
        self.assertEqual(news_pipeline.analyze_news_jobs(analyzer=analyzer,at=self.clock)['alerts'],2)
        news_pipeline.ingest_items([item],self.clock)
        self.assertEqual(news_pipeline.analyze_news_jobs(analyzer=analyzer,at=self.clock)['alerts'],0)
        alerts=self.rows("SELECT * FROM scanner_telegram_outbox WHERE event_type IN ('position_news','watchlist_news','stock_news','market_news')")
        self.assertEqual({a['event_type'] for a in alerts},{'position_news','watchlist_news'})
        session=Mock()
        with patch.dict(os.environ,{'TELEGRAM_BOT_TOKEN':'test','TELEGRAM_CHAT_ID':'-123','TELEGRAM_PERSONAL_NEWS_THREAD_ID':'650'}), patch.object(stock_scanner.requests,'Session',return_value=session):
            for alert in alerts:
                self.assertEqual(stock_scanner.send_telegram(alert['message'],{'telegram_enabled':True},alert['event_type']),'sent')
                self.assertEqual(session.post.call_args.kwargs['data']['message_thread_id'],650)
        self.assertEqual(before,self.rows('SELECT remaining_quantity,current_stop FROM scanner_trades WHERE is_shadow=0'))

    def test_relay_branding_removed_without_losing_original_attribution(self):
        text = 'לפי Axios|FJ, טראמפ ביקש משי לעצור את התמיכה באיראן. המידע פורסם בערוץ Telegram @financialjuice.'
        self.assertEqual(news_pipeline._telegram_bulletin_text(text),
                         'לפי Axios, טראמפ ביקש משי לעצור את התמיכה באיראן.')
        self.assertEqual(news_pipeline._telegram_bulletin_text('טראמפ ביקש משי - Axios|FJ'),
                         'טראמפ ביקש משי - Axios')

    def test_publication_time_is_readable_israel_time_summer_and_winter(self):
        self.assertEqual(news_pipeline._publication_time_he('2026-09-25T10:54:41Z'),
                         '25/09/2026 13:54 (שעון ישראל)')
        self.assertEqual(news_pipeline._publication_time_he('2026-01-01T23:30:00+00:00'),
                         '02/01/2026 01:30 (שעון ישראל)')
        self.assertEqual(news_pipeline._publication_time_he('invalid'), 'זמן לא זמין')

    def test_telegram_post_feed_to_translated_outbox_and_replay_dedup(self):
        item = {**self.item('telegram_channels', 'https://t.me/financialjuice/123'),
                'source_kind': 'telegram_post', 'source_excerpt': 'Economic release details.'}
        fetch = lambda state, at: {'items': [item], 'checkpoint': {'channels': {'financialjuice': {'last_id': 123}}}}
        news_pipeline.run_feed_cycle({'telegram_channels': fetch}, self.clock, force=True)
        analyzer = lambda rows: [dict(id=r['id'], related=True, title_he='עדכון כלכלי',
            summary_he='פורסמו נתונים כלכליים חדשים.', sentiment='neutral', materiality='medium',
            thesis_effect='unchanged', interpretation_he='ההשפעה אינה ודאית.', relevance=.9) for r in rows]
        news_pipeline.analyze_news_jobs(analyzer=analyzer, at=self.clock)
        news_pipeline.run_feed_cycle({'telegram_channels': fetch}, self.clock, force=True)
        news_pipeline.analyze_news_jobs(analyzer=analyzer, at=self.clock)
        alerts = self.rows("SELECT * FROM scanner_telegram_outbox WHERE event_type='market_news'")
        self.assertEqual(len(alerts), 1)
        self.assertNotIn('לא אומת מול מקור ראשוני', alerts[0]['message'])
        self.assertNotIn('תרגום/תקציר AI', alerts[0]['message'])
        self.assertNotIn(item['url'], alerts[0]['message'])
        self.assertNotIn('מקור:', alerts[0]['message'])
        self.assertNotIn('Telegram', alerts[0]['message'])
        self.assertEqual(self.rows('SELECT url FROM scanner_news')[0]['url'], item['url'])

    def setUp(self):
        legacy_digest = patch.dict(os.environ, {'TELEGRAM_NEWS_SINGLE_POSTS_ENABLED': 'false'})
        legacy_digest.start()
        self.addCleanup(legacy_digest.stop)
        self.directory = tempfile.TemporaryDirectory()
        self.original_path = database._SQLITE_DB_PATH
        database._SQLITE_DB_PATH = str(Path(self.directory.name) / "news.db")
        database.init_database()
        conn = database.get_db_connection()
        conn.execute("INSERT INTO agents(name,token,cash) VALUES('us-stock-scanner','test-token',100000)")
        conn.commit(); conn.close()
        with patch.dict(os.environ, {"STOCK_SCANNER_EXIT_STRATEGY": "single"}, clear=False):
            scanner_engine.initialize_runtime()
        self.clock = datetime(2026, 9, 14, 12, 0, tzinfo=UTC)

    def tearDown(self):
        database._SQLITE_DB_PATH = self.original_path
        self.directory.cleanup()

    def rows(self, sql, params=()):
        conn = database.get_db_connection()
        values = [dict(row) for row in conn.execute(sql, params).fetchall()]
        conn.close()
        return values

    def item(self, provider="federal_reserve", url="https://example.test/release", ticker=None):
        return {"provider": provider, "publisher": "Original Publisher", "title": "Company reports material update",
                "url": url, "published_at": self.clock.isoformat(), "source_excerpt": "Published source metadata.",
                "tickers": [ticker] if ticker else [], "scope": "universe" if ticker else "market",
                "source_kind": "headline_summary", "headline_only": True}

    def open_trade(self):
        signal = {"signal_id": 1, "ticker": "AAPL", "company": "Apple", "action": "BUY", "entry": 100,
                  "stop_loss": 97, "confidence": .9, "time_horizon": "1-4 weeks", "reason": "Verified thesis.",
                  "telegram_reason_he": "תזה מאומתת.", "relevant_news": [], "telegram_news_he": []}
        candidate = {"ticker": "AAPL", "company": "Apple", "technical_score": 7, "combined_rank_score": .9}
        with patch.object(scanner_engine, "now_z", return_value=(self.clock - timedelta(minutes=5)).isoformat()):
            scanner_engine.record_signal(signal, candidate, {"news_relevance": .9, "news_sentiment": .5}, {}, "scan")
        scanner_engine.process_bar("AAPL", {"at": self.clock.isoformat().replace("+00:00", "Z"),
                                              "open": 100, "high": 101, "low": 99, "close": 100})

    def test_periodic_collection_deduplicates_cross_provider_and_preserves_sources(self):
        def first(state, at):
            return {"items": [self.item()], "coverage": "fake shared feed", "checkpoint": {"cursor": "one"}}

        result = news_pipeline.run_feed_cycle({"federal_reserve": first}, self.clock, force=True)
        self.assertEqual(result["items_inserted"], 1)
        second_item = self.item("bls", "https://second.example.test/release")
        news_pipeline.ingest_items([second_item], self.clock + timedelta(minutes=1))
        self.assertEqual(len(self.rows("SELECT * FROM scanner_news")), 1)
        self.assertEqual(len(self.rows("SELECT * FROM scanner_news_sources")), 2)
        row = self.rows("SELECT * FROM scanner_news")[0]
        self.assertEqual(row["analysis_status"], "pending_analysis")
        self.assertIn("headline_and_feed_summary", row["source_facts_json"])

    def test_syndicated_source_title_update_does_not_create_second_article(self):
        primary = self.item()
        relay = self.item('bls', 'https://second.example.test/release')
        news_pipeline.ingest_items([primary, relay], self.clock)
        relay['title'] += ' - CNBC'
        news_pipeline.ingest_items([relay], self.clock + timedelta(minutes=1))
        self.assertEqual(len(self.rows('SELECT * FROM scanner_news')), 1)
        self.assertEqual(len(self.rows('SELECT * FROM scanner_news_sources')), 2)

    def test_market_lane_beats_fresh_bulk_and_aging_prevents_starvation(self):
        bulk={**self.item('sec_edgar','https://example.test/bulk','MSFT'), 'title':'Routine filing'}
        market={**self.item('telegram_channels','https://t.me/channel/1'), 'title':'Central bank decision'}
        news_pipeline.ingest_items([bulk,market],self.clock)
        seen=[]
        def analyzer(rows):
            seen.extend(r['title'] for r in rows)
            return [dict(id=r['id'],related=False,analysis_seconds=2.5) for r in rows]
        news_pipeline.analyze_news_jobs(limit=1,analyzer=analyzer,at=self.clock)
        self.assertEqual(seen,['Central bank decision'])
        later=self.clock+timedelta(hours=2)
        news_pipeline.ingest_items([{**market,'title':'Another central bank decision','url':'https://t.me/channel/2','published_at':later.isoformat()}],later)
        news_pipeline.analyze_news_jobs(limit=1,analyzer=analyzer,at=later)
        self.assertEqual(seen[-1],'Another central bank decision')
        for index in range(3,6):
            news_pipeline.ingest_items([{**market,'title':f'Fresh policy event {index}',
                'url':f'https://t.me/channel/{index}','published_at':later.isoformat()}],later)
            news_pipeline.analyze_news_jobs(limit=1,analyzer=analyzer,at=later)
        self.assertEqual(seen[-1],'Routine filing')  # Reserved fifth completion.
        saved=self.rows("SELECT analysis_seconds,analysis_finished_at FROM scanner_news WHERE title='Routine filing'")[0]
        self.assertEqual(saved['analysis_seconds'],2.5)
        self.assertEqual(saved['analysis_finished_at'],later.isoformat().replace('+00:00','Z'))

    def test_provider_cadence_rate_limit_backoff_and_recovery(self):
        calls = []

        def limited(state, at):
            calls.append(at)
            if len(calls) == 1:
                raise news_pipeline.ProviderRateLimited("limited", 600)
            return {"items": [], "coverage": "recovered"}

        first = news_pipeline.run_feed_cycle({"federal_reserve": limited}, self.clock, force=True)
        self.assertEqual(first["errors"], ["federal_reserve:rate_limited"])
        self.assertEqual(self.rows("SELECT status FROM scanner_news_providers WHERE provider='federal_reserve'")[0]["status"], "rate_limited")
        skipped = news_pipeline.run_feed_cycle({"federal_reserve": limited}, self.clock + timedelta(minutes=5))
        self.assertEqual(skipped["providers_checked"], 0)
        recovered = news_pipeline.run_feed_cycle({"federal_reserve": limited}, self.clock + timedelta(minutes=11))
        self.assertFalse(recovered["errors"])
        self.assertEqual(self.rows("SELECT status FROM scanner_news_providers WHERE provider='federal_reserve'")[0]["status"], "no_new")

    def test_stream_cycle_cannot_override_scheduled_feed_health(self):
        from unittest.mock import patch
        fetch = lambda *_: {'items': [], 'errors': ['media_deferred']}
        with patch('scanner_engine.set_service_status') as health, patch('news_events.control.active', return_value=False) as active:
            result = news_pipeline.run_feed_cycle({'telegram_channels': fetch}, self.clock,
                                                  force=True, telegram_stream=True)
        self.assertEqual(result['providers']['telegram_channels']['status'], 'degraded')
        health.assert_not_called()
        active.assert_not_called()  # An empty stream poll needs no ingestion transaction.

    def test_headline_only_yahoo_feed_rejects_wrong_company_assignment(self):
        fetched = [
            {"title": "Fortinet benefits from expanding cybersecurity demand", "publisher": "Wire",
             "url": "https://example.test/fortinet", "published_at": self.clock.isoformat()},
            {"title": "MSTR expands its bitcoin treasury", "publisher": "Wire",
             "url": "https://example.test/mstr", "published_at": self.clock.isoformat()},
        ]
        with patch.object(news_pipeline, "_priority_tickers",
                          return_value=([("MSTR", "Strategy Inc Common Stock Class A")], {}, "test")), \
             patch("news_events.yahoo_metadata.fetch_news", return_value=fetched):
            result = news_pipeline._fetch_yahoo_priority({}, self.clock)

        self.assertEqual([item["title"] for item in result["items"]], ["MSTR expands its bitcoin treasury"])
        self.assertEqual(result["items"][0]["tickers"], ["MSTR"])
        self.assertEqual(result["metrics"], {"received": 2, "rejected_assignment": 1})

    def test_ambiguous_tickers_require_verified_company_identity(self):
        rejected = (
            ("A", "Agilent Technologies Inc", "A new product from Microsoft"),
            ("IT", "Gartner Inc", "Microsoft increases IT spending"),
            ("ON", "ON Semiconductor Corporation", "Apple shares rise on new product launch"),
            ("UAL", "United Airlines Holdings Inc", "United Parcel Service reports earnings"),
        )
        accepted = (
            ("A", "Agilent Technologies Inc", "Agilent Technologies launches a new analyzer"),
            ("IT", "Gartner Inc", "Gartner publishes its latest technology outlook"),
            ("ON", "ON Semiconductor Corporation", "onsemi announces new power platform"),
            ("UAL", "United Airlines Holdings Inc", "United Airlines reports quarterly results"),
        )
        for ticker, company, title in rejected:
            with self.subTest(title=title):
                self.assertFalse(news_pipeline._headline_verifies_ticker(ticker, company, title))
        for ticker, company, title in accepted:
            with self.subTest(title=title):
                self.assertTrue(news_pipeline._headline_verifies_ticker(ticker, company, title))

    def test_missing_invalid_old_and_future_publication_times_are_rejected(self):
        items = []
        for index, value in enumerate((None, "not-a-date", (self.clock - timedelta(days=10)).isoformat(),
                                       (self.clock + timedelta(hours=1)).isoformat())):
            item = self.item(url=f"https://example.test/date-{index}")
            item["published_at"] = value
            items.append(item)
        result = news_pipeline.ingest_items(items, self.clock)
        self.assertEqual(result["inserted"], 0)
        self.assertEqual(result["rejected_date"], 4)
        self.assertFalse(self.rows("SELECT * FROM scanner_news"))

    def test_existing_market_never_uses_snapshot_collection_time_as_publication_time(self):
        conn = database.get_db_connection()
        conn.execute("""INSERT INTO market_news_snapshots(category,snapshot_key,items_json,summary_json,created_at)
                      VALUES('macro','undated-test',?,'{}',?)""",
                     (json.dumps([{"title": "Undated archive", "url": "https://example.test/undated"}]),
                      self.clock.isoformat()))
        conn.commit(); conn.close()
        result = news_pipeline._fetch_existing_market({}, self.clock)
        self.assertEqual(result["items"], [])

    def test_changed_source_version_requeues_once_without_losing_other_sources(self):
        first = self.item()
        news_pipeline.ingest_items([first], self.clock)
        news_pipeline.analyze_news_jobs(
            analyzer=lambda rows: [{"id": rows[0]["id"], "related": True, "summary_he": "תקציר.",
                                    "sentiment": "neutral", "materiality": "low",
                                    "thesis_effect": "unchanged", "interpretation_he": "לא ברור.",
                                    "relevance": .5}], at=self.clock)
        updated = {**first, "title": "Company reports a revised material update",
                   "source_excerpt": "Revised published metadata."}
        news_pipeline.ingest_items([updated], self.clock + timedelta(minutes=5))
        self.assertEqual(len(self.rows("SELECT * FROM scanner_news")), 1)
        self.assertEqual(len(self.rows("SELECT * FROM scanner_news_sources")), 1)
        self.assertEqual(self.rows("SELECT status FROM scanner_news_jobs")[0]["status"], "pending")
        news_pipeline.ingest_items([updated], self.clock + timedelta(minutes=6))
        self.assertEqual(len(self.rows("SELECT * FROM scanner_news_sources")), 1)

    def test_old_archive_item_is_not_queued_as_fresh_news(self):
        old = {**self.item(), "published_at": (self.clock - timedelta(days=10)).isoformat()}
        result = news_pipeline.ingest_items([old], self.clock)
        self.assertEqual(result["inserted"], 0)
        self.assertFalse(self.rows("SELECT * FROM scanner_news_jobs"))

    def test_material_open_position_news_is_immediate_deduped_and_never_mutates_trade(self):
        self.open_trade()
        before = self.rows("SELECT remaining_quantity,current_stop FROM scanner_trades WHERE is_shadow=0")[0]
        news_pipeline.ingest_items([self.item("yahoo_priority", "https://example.test/aapl", "AAPL")], self.clock)

        def analyzer(rows):
            return [{"id": rows[0]["id"], "related": True, "summary_he": "החברה פרסמה עדכון מהותי.",
                     "sentiment": "positive", "materiality": "high", "thesis_effect": "supports",
                     "interpretation_he": "פרשנות AI זהירה: העדכון עשוי לתמוך בתזה, אך קיימת אי־ודאות.",
                     "relevance": .98}]

        first = news_pipeline.analyze_news_jobs(analyzer=analyzer, at=self.clock)
        second = news_pipeline.analyze_news_jobs(analyzer=analyzer, at=self.clock + timedelta(minutes=1))
        after = self.rows("SELECT remaining_quantity,current_stop FROM scanner_trades WHERE is_shadow=0")[0]
        self.assertEqual(first["alerts"], 1)
        self.assertEqual(second["alerts"], 0)
        self.assertEqual(before, after)
        self.assertEqual(len(self.rows("SELECT * FROM scanner_trade_news")), 1)
        self.assertEqual(len(self.rows("SELECT * FROM scanner_telegram_outbox WHERE event_type='position_news'")), 1)

    def test_timestamp_correction_never_resends_the_same_article(self):
        self.open_trade()
        item = self.item("yahoo_priority", "https://example.test/aapl-corrected-time", "AAPL")
        news_pipeline.ingest_items([item], self.clock)

        def analyzer(rows):
            return [{"id": row["id"], "related": True, "summary_he": "עדכון מהותי.",
                     "sentiment": "positive", "materiality": "high", "thesis_effect": "supports",
                     "interpretation_he": "המידע עשוי לתמוך בתזה, עם אי־ודאות.", "relevance": .98}
                    for row in rows]

        first = news_pipeline.analyze_news_jobs(analyzer=analyzer, at=self.clock)
        corrected = {**item, "published_at": (self.clock + timedelta(minutes=3)).isoformat()}
        news_pipeline.ingest_items([corrected], self.clock + timedelta(minutes=4))
        second = news_pipeline.analyze_news_jobs(analyzer=analyzer, at=self.clock + timedelta(minutes=4))

        self.assertEqual(first["alerts"], 1)
        self.assertEqual(second["alerts"], 0)
        self.assertEqual(len(self.rows("SELECT * FROM scanner_news")), 1)
        self.assertEqual(len(self.rows("SELECT * FROM scanner_telegram_outbox WHERE event_type='position_news'")), 1)

    def test_watchlist_collects_and_alerts_without_signal_or_position(self):
        scanner_engine.set_news_watchlist("NVDA", "NVIDIA")
        selected, _, coverage = news_pipeline._priority_tickers(20, {})
        self.assertIn(("NVDA", "NVIDIA"), selected)
        self.assertIn("1 watchlist", coverage)
        news_pipeline.ingest_items([self.item("yahoo_priority", "https://example.test/nvda", "NVDA")], self.clock)
        self.assertEqual(self.rows("SELECT scope FROM scanner_news")[0]["scope"], "watchlist")
        self.assertEqual(self.rows("SELECT priority FROM scanner_news_jobs")[0]["priority"], 80)

        def analyzer(rows):
            return [{"id": rows[0]["id"], "related": True, "title_he": "עדכון מהותי",
                     "summary_he": "החברה פרסמה עדכון מהותי.", "sentiment": "positive",
                     "materiality": "high", "thesis_effect": "unchanged",
                     "interpretation_he": "עשויה להיות השפעה חיובית, אך קיימת אי־ודאות.", "relevance": .98}]

        first = news_pipeline.analyze_news_jobs(analyzer=analyzer, at=self.clock)
        second = news_pipeline.analyze_news_jobs(analyzer=analyzer, at=self.clock + timedelta(minutes=1))
        self.assertEqual(first["alerts"], 1)
        self.assertEqual(second["alerts"], 0)
        self.assertFalse(self.rows("SELECT * FROM scanner_signals"))
        self.assertFalse(self.rows("SELECT * FROM scanner_trades"))
        alerts = self.rows("SELECT * FROM scanner_telegram_outbox WHERE event_type='watchlist_news'")
        self.assertEqual(len(alerts), 1)
        self.assertIn("ללא עסקה", alerts[0]["message"])

    def test_signed_supply_partnership_queues_one_personal_alert(self):
        from news_subscriptions import personal_delivery_message

        scanner_engine.set_news_watchlist('MU', 'Micron Technology Inc.')
        confirmed = {**self.item('yahoo_priority', 'https://example.test/signed', 'MU'),
                     'title': 'Micron signs a $2 billion multiyear partnership with Atlas Systems to supply DRAM chips'}
        proposed = {**self.item('yahoo_priority', 'https://example.test/proposed', 'MU'),
                    'title': 'Micron plans to sign a multiyear partnership with Vector Systems to supply DRAM chips'}
        with patch.dict(os.environ, {'AI_TRADER_OPERATION_MODE': 'news_only',
                                     'STOCK_SCANNER_PUBLIC_NEWS_STRICT_QUALITY_ENABLED': 'true'}):
            news_pipeline.ingest_items([confirmed, proposed], self.clock)
            news_pipeline.analyze_news_jobs(analyzer=self.strong_analyzer, at=self.clock)
            news_pipeline.analyze_news_jobs(analyzer=self.strong_analyzer, at=self.clock + timedelta(minutes=1))
            notices = self.rows("SELECT * FROM scanner_telegram_outbox WHERE event_type='watchlist_news'")
            self.assertEqual(len(notices), 1)
            accepted = self.rows("SELECT id FROM scanner_news WHERE url='https://example.test/signed'")[0]
            self.assertTrue(notices[0]['dedupe_key'].startswith(f"watchlist-news:{accepted['id']}:"))
            self.assertIn('MU', personal_delivery_message(notices[0]))

    def test_alphabet_sibling_routes_to_enabled_class_without_rewriting_source(self):
        from news_subscriptions import personal_delivery_message

        scanner_engine.set_news_watchlist('GOOGL', 'Alphabet Inc.')
        article = {**self.item('yahoo_priority', 'https://example.test/alphabet', 'GOOG'),
                   'title': 'Google signs a multiyear data-center supply contract'}
        with patch.dict(os.environ, {'STOCK_SCANNER_PUBLIC_NEWS_STRICT_QUALITY_ENABLED': 'true'}):
            news_pipeline.ingest_items([article], self.clock)
            row = self.rows('SELECT scope,verified_tickers_json FROM scanner_news')[0]
            self.assertEqual(row['scope'], 'watchlist')
            self.assertEqual(json.loads(row['verified_tickers_json']), ['GOOG'])
            news_pipeline.analyze_news_jobs(analyzer=self.strong_analyzer, at=self.clock)
            notices = self.rows("SELECT * FROM scanner_telegram_outbox WHERE event_type='watchlist_news'")
            self.assertEqual(len(notices), 1)
            self.assertTrue(notices[0]['dedupe_key'].endswith(':GOOGL'))
            self.assertIn('GOOGL', personal_delivery_message(notices[0]))
            self.assertFalse(self.rows("SELECT * FROM scanner_telegram_outbox WHERE event_type='stock_news'"))
            scanner_engine.set_news_watchlist('GOOGL', enabled=False)
            self.assertIsNone(personal_delivery_message(notices[0]))

    def test_micron_watchlist_uses_brand_at_ingestion_and_delivery(self):
        from news_subscriptions import personal_delivery_message

        scanner_engine.set_news_watchlist('MU', 'Micron Technology, Inc.')
        issuer = {**self.item('yahoo_priority', 'https://example.test/micron', 'MU'),
                  'title': 'Micron opens a new semiconductor factory'}
        comparison = {**self.item('yahoo_priority', 'https://example.test/other', 'MU'),
                      'title': 'NVIDIA raises guidance; unlike Micron it expects growth'}
        with patch.dict(os.environ, {'STOCK_SCANNER_PUBLIC_NEWS_STRICT_QUALITY_ENABLED': 'true'}), \
             patch('news_events.yahoo_metadata.fetch_news', return_value=[issuer, comparison]):
            result = news_pipeline._fetch_yahoo_priority({}, self.clock)
            self.assertEqual([row['title'] for row in result['items']], [issuer['title']])
            news_pipeline.ingest_items(result['items'], self.clock)
            news_pipeline.analyze_news_jobs(analyzer=self.strong_analyzer, at=self.clock)
            notices = self.rows("SELECT * FROM scanner_telegram_outbox WHERE event_type='watchlist_news'")
            self.assertEqual(len(notices), 1)
            self.assertIn('MU', personal_delivery_message(notices[0]))

    def test_alphabet_preferred_tag_needs_company_subject_for_common_watchlist(self):
        from news_subscriptions import personal_delivery_message

        scanner_engine.set_news_watchlist('GOOGL', 'Alphabet Inc.')
        fixtures = [
            ('GOOGN', 'Google signs a multiyear data-center supply contract', 'watchlist'),
            ('GOOGM', 'Alphabet acquires a cloud infrastructure company', 'watchlist'),
            ('GOOGN', 'GOOGN price and yield change', 'universe'),
            ('GOOGM', 'NVIDIA raises guidance; unlike Google it expects growth', 'universe'),
        ]
        with patch.dict(os.environ, {'STOCK_SCANNER_PUBLIC_NEWS_STRICT_QUALITY_ENABLED': 'true'}):
            for i, (symbol, title, scope) in enumerate(fixtures):
                article = {**self.item('yahoo_priority', f'https://example.test/issuer/{i}', symbol),
                           'title': title}
                news_pipeline.ingest_items([article], self.clock)
                row = self.rows('SELECT scope,ticker,verified_tickers_json FROM scanner_news ORDER BY id DESC LIMIT 1')[0]
                self.assertEqual((row['scope'], row['ticker'], json.loads(row['verified_tickers_json'])),
                                 (scope, symbol, [symbol]))
            news_pipeline.analyze_news_jobs(analyzer=self.strong_analyzer, limit=4, at=self.clock)
            notices = self.rows("SELECT * FROM scanner_telegram_outbox WHERE event_type='watchlist_news'")
            self.assertEqual(len(notices), 2)
            for notice in notices:
                self.assertTrue(notice['dedupe_key'].endswith(':GOOGL'))
                self.assertIn('GOOGL', personal_delivery_message(notice))

    def test_alphabet_share_classes_share_one_watchlist_alert_across_sources(self):
        scanner_engine.set_news_watchlist('GOOG', 'Alphabet Inc.')
        scanner_engine.set_news_watchlist('GOOGL', 'Alphabet Inc.')
        title = 'Google signs a multiyear data-center supply contract'
        with patch.dict(os.environ, {'STOCK_SCANNER_PUBLIC_NEWS_STRICT_QUALITY_ENABLED': 'true'}):
            for ticker in ('GOOG', 'GOOGL'):
                row = {**self.item('yahoo_priority', f'https://example.test/{ticker}', ticker), 'title': title}
                news_pipeline.ingest_items([row], self.clock)
                news_pipeline.analyze_news_jobs(analyzer=self.strong_analyzer, at=self.clock)
            self.assertEqual(len(self.rows('SELECT id FROM scanner_news')), 2)
            notices = self.rows("SELECT dedupe_key FROM scanner_telegram_outbox WHERE event_type='watchlist_news'")
            self.assertEqual(len(notices), 1)
            self.assertTrue(notices[0]['dedupe_key'].endswith(':GOOG'))

    def test_yahoo_preserves_original_share_class_for_watchlist_alias(self):
        from news_events.yahoo_metadata import normalize_news

        at = self.clock.timestamp()
        source = {'news': [{'title': 'Google signs a contract', 'link': 'https://example.test/google',
                            'relatedTickers': ['GOOG'], 'providerPublishTime': int(at)}]}
        self.assertEqual(normalize_news(source, 'GOOGL', 'Alphabet', 168, at), [])
        items = normalize_news(source, 'GOOGL', 'Alphabet', 168, at,
                               issuer_tickers=news_pipeline.watchlist_issuer_tickers('GOOGL'))
        self.assertEqual(items[0]['provider_tickers'], ['GOOG'])

    def test_watched_alphabet_yahoo_lookup_accepts_preferred_metadata_for_verified_subject(self):
        from news_events.yahoo_metadata import normalize_news

        scanner_engine.set_news_watchlist('GOOGL', 'Alphabet Inc.')
        at = self.clock.timestamp()
        payload = {'news': [
            {'title': 'Google signs a multiyear data-center supply contract',
             'link': 'https://example.test/google', 'relatedTickers': ['GOOGN'], 'providerPublishTime': int(at)},
            {'title': 'GOOGM price and yield change',
             'link': 'https://example.test/googm', 'relatedTickers': ['GOOGM'], 'providerPublishTime': int(at)},
        ]}

        def fetch(ticker, company, age, *, issuer_tickers=None):
            self.assertEqual(ticker, 'GOOGL')
            return normalize_news(payload, ticker, company, age, at, issuer_tickers=issuer_tickers)

        with patch.object(news_pipeline, '_priority_tickers', return_value=([('GOOGL', 'Alphabet Inc.')], {}, 'test')), \
             patch('news_events.yahoo_metadata.fetch_news', side_effect=fetch) as provider:
            result = news_pipeline._fetch_yahoo_priority({}, self.clock)
        provider.assert_called_once()
        self.assertEqual([item['tickers'] for item in result['items']], [['GOOGN']])
        self.assertEqual(result['metrics']['rejected_assignment'], 1)

    def test_news_only_watchlist_keeps_one_leadership_notice_and_independent_update(self):
        from news_subscriptions import personal_delivery_message

        scanner_engine.set_news_watchlist('NVDA', 'NVIDIA Corporation')
        cases = [
            '$NVDA - NVIDIA Board reinstates Jensen Huang as CEO',
            'Nvidia stock soars 31% as Jensen Huang returns as CEO',
            'Qualcomm Jumps 9.8% as Chip Stocks Rally on Nvidia News',
            'NVIDIA has formed a national security and export control committee',
            'NVIDIA shares extend premarket gains, last up 27%',
            "Nvidia's Jensen Huang net worth rises after the rally",
        ]
        with patch.dict(os.environ, {'AI_TRADER_OPERATION_MODE':'news_only',
                                     'STOCK_SCANNER_PUBLIC_NEWS_STRICT_QUALITY_ENABLED':'true'}):
            for index, title in enumerate(cases):
                at = self.clock + timedelta(minutes=index)
                row = {**self.item('yahoo_priority', f'https://example.test/event/{index}', 'NVDA'),
                       'title': title, 'published_at': at.isoformat()}
                news_pipeline.ingest_items([row], at)
                news_pipeline.analyze_news_jobs(analyzer=self.strong_analyzer, at=at)
            notices = self.rows("""SELECT o.*,n.title FROM scanner_telegram_outbox o JOIN scanner_news n
                ON o.dedupe_key LIKE ('watchlist-news:' || n.id || ':%')
                WHERE event_type='watchlist_news' ORDER BY o.id""")
            self.assertEqual([notice['title'] for notice in notices], [cases[0], cases[3]])
            self.assertTrue(all(personal_delivery_message(notice) for notice in notices))

    def test_news_only_watchlist_sends_analyst_action_to_existing_specialist_route(self):
        from news_analyst_routing import analyst_for_outbox

        scanner_engine.set_news_watchlist('NVDA', 'NVIDIA Corporation')
        env = {'AI_TRADER_OPERATION_MODE':'news_only', 'STOCK_SCANNER_PUBLIC_NEWS_STRICT_QUALITY_ENABLED':'true',
               'TELEGRAM_ANALYST_UPDATES_TOPIC_ENABLED':'true', 'TELEGRAM_ANALYST_UPDATES_THREAD_ID':'17'}
        row = {**self.item('yahoo_priority', 'https://example.test/rating', 'NVDA'),
               'title': 'Bernstein raises Nvidia to Outperform from Market Perform'}
        with patch.dict(os.environ, env):
            news_pipeline.ingest_items([row], self.clock)
            news_pipeline.analyze_news_jobs(analyzer=self.strong_analyzer, at=self.clock)
            self.assertFalse(self.rows("SELECT id FROM scanner_telegram_outbox WHERE event_type='watchlist_news'"))
            rows = self.rows("SELECT * FROM scanner_telegram_outbox WHERE event_type='stock_news'")
            self.assertEqual(len(rows), 1)
            self.assertTrue(analyst_for_outbox(rows[0]))

    def test_multi_ticker_news_alerts_position_and_other_watchlist_without_duplicates(self):
        self.open_trade()
        scanner_engine.set_news_watchlist("NVDA", "NVIDIA")
        conn = database.get_db_connection()
        conn.execute("UPDATE scanner_news_watchlist SET created_at=? WHERE ticker='NVDA'",
                     ((self.clock - timedelta(minutes=1)).isoformat(),))
        conn.commit(); conn.close()
        item = self.item("yahoo_priority", "https://example.test/aapl-nvda")
        item["tickers"] = ["AAPL", "NVDA"]
        news_pipeline.ingest_items([item], self.clock)

        def analyzer(rows):
            return [{"id": rows[0]["id"], "related": True, "title_he": "עדכון משותף",
                     "summary_he": "עדכון מהותי לשתי החברות.", "sentiment": "positive",
                     "materiality": "high", "thesis_effect": "supports",
                     "interpretation_he": "עשויה להיות השפעה חיובית, אך קיימת אי־ודאות.", "relevance": .98}]

        first = news_pipeline.analyze_news_jobs(analyzer=analyzer, at=self.clock)
        second = news_pipeline.analyze_news_jobs(analyzer=analyzer, at=self.clock + timedelta(minutes=1))
        self.assertEqual(first["alerts"], 2)
        self.assertEqual(second["alerts"], 0)
        self.assertEqual(len(self.rows("SELECT * FROM scanner_telegram_outbox WHERE event_type='position_news'")), 1)
        watched = self.rows("SELECT * FROM scanner_telegram_outbox WHERE event_type='watchlist_news'")
        self.assertEqual(len(watched), 1)
        self.assertIn("NVDA", watched[0]["message"])

    def test_distinct_high_quality_stock_news_all_alert_without_position_or_watchlist(self):
        news_pipeline.ingest_items([self.item("yahoo_priority", "https://example.test/nvda-broad", "NVDA")], self.clock)

        def analyzer(rows):
            return [{"id": row["id"], "related": True, "title_he": "עדכון מהותי",
                     "summary_he": "עדכון חשוב למניה.", "sentiment": "positive",
                     "materiality": "high", "thesis_effect": "unchanged",
                     "interpretation_he": "ייתכן אפקט חיובי, אך קיימת אי־ודאות.", "relevance": .95}
                    for row in rows]

        with patch.dict(os.environ, {
            "STOCK_SCANNER_TELEGRAM_BROAD_NEWS_MIN_RELEVANCE": ".80",
        }, clear=False):
            first = news_pipeline.analyze_news_jobs(analyzer=analyzer, at=self.clock)
            later = {**self.item("yahoo_priority", "https://example.test/nvda-broad-2", "NVDA"),
                     "title": "A second material NVDA update"}
            news_pipeline.ingest_items([later], self.clock + timedelta(hours=1))
            second = news_pipeline.analyze_news_jobs(analyzer=analyzer, at=self.clock + timedelta(hours=1))
        self.assertEqual(first["alerts"], 1)
        self.assertEqual(second["alerts"], 1)
        alerts = self.rows("SELECT * FROM scanner_telegram_outbox WHERE event_type='stock_news'")
        self.assertEqual(len(alerts), 2)
        self.assertIn("NVDA", alerts[0]["message"])
        self.assertIn("אינה סיגנל", alerts[0]["message"])

    def test_broad_stock_news_blocks_low_materiality_and_below_seventy(self):
        items = []
        for index, ticker in enumerate(("NVDA", "AMD"), 1):
            item = self.item("yahoo_priority", f"https://example.test/weak-{index}", ticker)
            item["title"] = f"Candidate update {index}"
            items.append(item)
        news_pipeline.ingest_items(items, self.clock)

        def analyzer(rows):
            output = []
            for index, row in enumerate(rows):
                output.append({"id": row["id"], "related": True, "summary_he": "עדכון.",
                               "sentiment": "positive", "materiality": "low" if index == 0 else "high",
                               "thesis_effect": "unchanged", "interpretation_he": "לא ברור.",
                               "relevance": .95 if index == 0 else .69})
            return output

        news_pipeline.analyze_news_jobs(limit=10, analyzer=analyzer, at=self.clock)
        self.assertFalse(self.rows("SELECT * FROM scanner_telegram_outbox WHERE event_type='stock_news'"))

    def test_broad_stock_news_requires_strict_provider_verified_ticker(self):
        conn = database.get_db_connection()
        conn.execute("""INSERT INTO scanner_news(
            fingerprint,ticker,scope,title,publisher,url,published_at,analysis_status,fetched_at,
            verified_tickers_json,content_hash,provider,updated_at)
            VALUES('unverified-nvda','NVDA','universe','Unverified ticker claim','Publisher',
                   'https://example.test/unverified',?,'pending_analysis',?,'[]','v1','legacy',?)""",
                     (self.clock.isoformat(), self.clock.isoformat(), self.clock.isoformat()))
        news_id = conn.execute("SELECT id FROM scanner_news WHERE fingerprint='unverified-nvda'").fetchone()[0]
        conn.execute("""INSERT INTO scanner_news_jobs(news_id,priority,status,next_attempt_at,created_at,updated_at)
                      VALUES(?,70,'pending',?,?,?)""", (news_id, self.clock.isoformat(), self.clock.isoformat(), self.clock.isoformat()))
        conn.commit(); conn.close()
        result = news_pipeline.analyze_news_jobs(analyzer=lambda rows: [{
            "id": rows[0]["id"], "related": True, "summary_he": "טענה לא מאומתת.",
            "sentiment": "positive", "materiality": "high", "thesis_effect": "unchanged",
            "interpretation_he": "אין אימות טיקר.", "relevance": .99,
        }], at=self.clock)
        self.assertEqual(result["alerts"], 0)
        self.assertFalse(self.rows("SELECT * FROM scanner_telegram_outbox WHERE event_type='stock_news'"))

    def test_broad_news_relevance_floor_cannot_be_lowered_below_seventy_percent(self):
        with patch.dict(os.environ, {"STOCK_SCANNER_TELEGRAM_BROAD_NEWS_MIN_RELEVANCE": ".65"}, clear=False):
            self.assertEqual(news_pipeline.feed_settings()["broad_alert_min_relevance"], .70)

    def test_all_distinct_official_high_quality_market_news_alert(self):
        items = []
        for index in range(3):
            item = self.item("federal_reserve", f"https://example.test/fed-{index}")
            item["title"] = f"Federal Reserve material release {index}"
            items.append(item)
        news_pipeline.ingest_items(items, self.clock)

        def analyzer(rows):
            return [{"id": row["id"], "related": True, "title_he": "עדכון מאקרו",
                     "summary_he": "הפדרל ריזרב פרסם עדכון.", "sentiment": "mixed",
                     "materiality": "high", "thesis_effect": "unchanged",
                     "interpretation_he": "עשויה להיות השפעה רחבה, אך קיימת אי־ודאות.", "relevance": .95}
                    for row in rows]

        result = news_pipeline.analyze_news_jobs(limit=10, analyzer=analyzer, at=self.clock)
        self.assertEqual(result["alerts"], 3)
        alerts = self.rows("SELECT * FROM scanner_telegram_outbox WHERE event_type='market_news'")
        self.assertEqual(len(alerts), 3)
        self.assertEqual(len(self.rows("SELECT * FROM scanner_news_broadcast_alerts WHERE channel='market'")), 3)

    def test_general_neutral_bulletin_is_short_and_deduplicated(self):
        news_pipeline.ingest_items([self.item('existing_market')], self.clock)
        def analyze(rows):
            return [dict(id=r['id'], related=True, title_he='נתוני הכלכלה פורסמו',
                         summary_he='תקציר', interpretation_he='יש לעקוב אחר פרסום ההחלטה בפועל.',
                         sentiment='neutral', materiality='medium', relevance=.8) for r in rows]
        result = news_pipeline.analyze_news_jobs(analyzer=analyze, at=self.clock)
        self.assertEqual(result['alerts'], 1)
        bulletin = self.rows("SELECT message FROM scanner_telegram_outbox WHERE event_type='market_news'")[0]['message']
        self.assertIn('משמעות אפשרית לסוחר (AI): יש לעקוב אחר פרסום ההחלטה בפועל.', bulletin)
        conn = database.get_db_connection()
        conn.execute("UPDATE scanner_news_jobs SET status='pending'")
        conn.commit(); conn.close()
        self.assertEqual(news_pipeline.analyze_news_jobs(analyzer=analyze, at=self.clock)['alerts'], 0)
        self.assertEqual(len(self.rows("SELECT * FROM scanner_telegram_outbox WHERE event_type='market_news'")), 1)

    def test_general_bulletin_rejects_stale_low_quality_and_disabled(self):
        news_pipeline.ingest_items([self.item('existing_market')], self.clock)
        row = self.rows('SELECT * FROM scanner_news')[0]
        result = dict(related=True, title_he='עדכון כלכלי', materiality='medium', relevance=.8)
        conn = database.get_db_connection(); cur = conn.cursor()
        self.assertFalse(news_pipeline._queue_general_bulletin(cur, row, result,
                         self.clock + timedelta(hours=7), self.clock.isoformat()))
        self.assertFalse(news_pipeline._queue_general_bulletin(cur, row, {**result, 'related':False},
                         self.clock, self.clock.isoformat()))
        with patch.dict(os.environ, {'STOCK_SCANNER_GENERAL_NEWS_ENABLED':'false'}):
            self.assertFalse(news_pipeline._queue_general_bulletin(cur, row, result, self.clock, self.clock.isoformat()))
        conn.close()

    def test_general_routine_low_materiality_neutral_news_is_allowed(self):
        news_pipeline.ingest_items([self.item('ecb')], self.clock)
        result = news_pipeline.analyze_news_jobs(analyzer=lambda rows: [dict(
            id=r['id'], related=True, title_he='פורסמו נתוני הלוואות', sentiment='neutral',
            materiality='low', relevance=.6) for r in rows], at=self.clock)
        self.assertEqual(result['alerts'], 1)
        self.assertEqual(self.rows('SELECT event_type FROM scanner_telegram_outbox')[0]['event_type'], 'market_news')
        self.assertFalse(self.rows('SELECT * FROM scanner_signals'))

    def test_global_voices_attributes_author_and_license_and_uses_conditional_fetch(self):
        xml = b'''<rss xmlns:dc="http://purl.org/dc/elements/1.1/"><channel><item>
        <title>Technology policy update</title><link>https://globalvoices.org/example/</link>
        <pubDate>Mon, 14 Sep 2026 12:00:00 GMT</pubDate><dc:creator>Test Author</dc:creator>
        <description>Do not copy the article</description></item></channel></rss>'''
        with patch.object(news_pipeline, '_request', return_value=(xml, {'etag':'v1'})):
            fetched = news_pipeline._fetch_global_voices({}, self.clock)
        self.assertEqual(fetched['items'][0]['publisher'], 'Global Voices — Test Author')
        self.assertEqual(fetched['items'][0]['source_excerpt'], '')
        news_pipeline.ingest_items(fetched['items'], self.clock)
        news_pipeline.analyze_news_jobs(analyzer=lambda rows: [dict(id=r['id'], related=True,
            title_he='עדכון טכנולוגיה', sentiment='neutral', materiality='low', relevance=.7)
            for r in rows], at=self.clock)
        message = self.rows('SELECT message FROM scanner_telegram_outbox')[0]['message']
        self.assertTrue(message.startswith('Global Voices — Test Author'))
        self.assertIn('https://creativecommons.org/licenses/by/3.0/', message)
        with patch.object(news_pipeline, '_request', return_value=(None, {})) as request:
            unchanged = news_pipeline._fetch_global_voices({'etag':'v1'}, self.clock)
        self.assertEqual(unchanged['status'], 'not_modified')
        self.assertEqual(request.call_args.args[1]['etag'], 'v1')

    def test_general_relevance_floor_and_verified_stock_separation(self):
        news_pipeline.ingest_items([self.item('existing_market', ticker='AAPL')], self.clock)
        row = self.rows('SELECT * FROM scanner_news')[0]
        conn = database.get_db_connection()
        self.assertFalse(news_pipeline._queue_general_bulletin(conn.cursor(), row,
            dict(related=True,title_he='עדכון',relevance=.9), self.clock, self.clock.isoformat()))
        conn.close()

    def test_fresh_translated_market_item_gets_one_general_analysis(self):
        news_pipeline.ingest_items([self.item('existing_market')], self.clock)
        conn = database.get_db_connection()
        conn.execute("UPDATE scanner_news SET analysis_status='translated'")
        conn.execute("UPDATE scanner_news_jobs SET status='done'")
        conn.commit(); conn.close()
        def analyze(rows):
            return [dict(id=r['id'], related=True, title_he='עדכון כלכלה',
                         sentiment='neutral', materiality='medium', relevance=.8) for r in rows]
        self.assertEqual(news_pipeline.analyze_news_jobs(analyzer=analyze, at=self.clock)['alerts'], 1)
        self.assertEqual(news_pipeline.analyze_news_jobs(analyzer=analyze, at=self.clock)['analyzed'], 0)

    def test_legacy_analyzer_uses_original_headline_not_generated_summary(self):
        with patch.object(scanner_engine, '_ollama_json', return_value={'items': []}) as model:
            news_pipeline._default_analyzer([dict(id=1, scope='market', title='Original headline',
                publisher='Publisher', url='https://example.test', published_at=self.clock.isoformat(),
                summary_he='AI text is not source evidence')])
        facts = model.call_args.args[1]['source']
        self.assertEqual(facts['title'], 'Original headline')
        self.assertNotIn('AI text', json.dumps(facts))

    def test_quality_failure_terminal_without_repeating_ai_and_idle_recovers(self):
        news_pipeline.ingest_items([self.item()], self.clock)
        analyzer = lambda rows: [{'id': r['id'], '_error': 'news_quality_rejected'} for r in rows]
        with patch.dict(os.environ, {'STOCK_SCANNER_NEWS_ANALYSIS_MAX_ATTEMPTS':'1'}):
            news_pipeline.analyze_news_jobs(analyzer=analyzer, at=self.clock)
        self.assertEqual(self.rows('SELECT status FROM scanner_news_jobs')[0]['status'], 'quality_rejected')
        news_pipeline.analyze_news_jobs(analyzer=analyzer, at=self.clock + timedelta(hours=1))
        self.assertEqual(self.rows("SELECT status FROM scanner_service_status WHERE component='news_ai'")[0]['status'], 'idle')
        self.assertEqual(self.rows('SELECT attempts FROM scanner_news_jobs')[0]['attempts'],1)
        self.assertFalse(self.rows('SELECT * FROM scanner_telegram_outbox'))

    def test_missing_hebrew_is_terminal_quality_not_transport_retry(self):
        news_pipeline.ingest_items([self.item()],self.clock)
        analyzer=lambda rows:[{'id':r['id'],'_error':'ValueError:news_missing_hebrew'} for r in rows]
        news_pipeline.analyze_news_jobs(analyzer=analyzer,at=self.clock)
        news_pipeline.analyze_news_jobs(analyzer=analyzer,at=self.clock+timedelta(hours=2))
        row=self.rows('SELECT status,attempts FROM scanner_news_jobs')[0]
        self.assertEqual(row['status'],'quality_rejected')
        self.assertEqual(row['attempts'],1)
        self.assertFalse(self.rows('SELECT * FROM scanner_telegram_outbox'))

    def test_semantic_duplicate_keeps_source_link_without_second_alert(self):
        news_pipeline.ingest_items([self.item()], self.clock)
        def analyzer(rows):
            return [dict(id=r['id'],related=True,title_he='עדכון רשמי',sentiment='neutral',
                         materiality='low',relevance=.9,quality_version=2) for r in rows]
        news_pipeline.analyze_news_jobs(analyzer=analyzer, at=self.clock)
        first = self.rows('SELECT id FROM scanner_news')[0]['id']
        news_pipeline.ingest_items([self.item(url='https://example.test/second') | {'title':'Second report on same event'}], self.clock)
        news_pipeline.analyze_news_jobs(analyzer=lambda rows:[dict(r,duplicate_of=first) for r in analyzer(rows)],at=self.clock)
        self.assertEqual(len(self.rows('SELECT * FROM scanner_telegram_outbox')),1)
        self.assertEqual(self.rows('SELECT analysis_status FROM scanner_news WHERE id!=?',(first,))[0]['analysis_status'],'duplicate_event')
        self.assertIn('https://example.test/second',self.rows('SELECT alternate_sources_json FROM scanner_news WHERE id=?',(first,))[0]['alternate_sources_json'])

    def test_relay_credit_edit_across_restart_and_syndication(self):
        """An edited Telegram credit must not reopen an acknowledged story."""
        from news_publication_gate import FLAG
        from news_quality import PUBLIC_EDITORIAL_VERSION

        env = {'AI_TRADER_OPERATION_MODE': 'news_only', 'NEWS_EVENTS_RUNTIME': 'false',
               'STOCK_SCANNER_PUBLIC_TRANSLATION_ONLY_ENABLED': 'true',
               'STOCK_SCANNER_PUBLIC_NEWS_STRICT_QUALITY_ENABLED': 'false',
               'TELEGRAM_NEWS_HOURLY_DIGEST_ENABLED': 'true', 'TELEGRAM_NEWS_YAHOO_DIGEST_ONLY_ENABLED': 'true',
               'TELEGRAM_NEWS_SINGLE_POSTS_ENABLED': 'true', 'TELEGRAM_CHAT_ID': '-100123',
               'TELEGRAM_MARKET_NEWS_THREAD_ID': '21', FLAG: 'true'}
        title = 'Russian crypto investor linked to powerful Moscow figures and his wife found dead in Dubai.'
        body = 'The investor, identified only by his first name, owed nearly 1 billion rubles.'
        shown = 'משקיע קריפטו רוסי עם קשרים במוסקבה ואשתו נמצאו מתים בדובאי'
        calls = []

        def publish(at, prefix='JUST IN: ', credit='@ExampleFeed', text=body,
                    url='https://t.me/examplefeed/42', copy=shown):
            original = prefix + title
            item = dict(self.item('telegram_channels', url), title=original,
                        source_excerpt=f'{original}\n\n{text}\n\n{credit}')
            def translate(rows):
                calls.extend(r['id'] for r in rows)
                return [dict(id=r['id'], title_he=copy, summary_he='', interpretation_he='',
                             quality_version=PUBLIC_EDITORIAL_VERSION, related=True,
                             _public_translation_only=True) for r in rows]
            with (patch.object(scanner_engine, 'now_z', return_value=news_pipeline._z(at)),
                  patch.object(scanner_engine, 'datetime', wraps=datetime) as clock):
                clock.now.return_value = at
                news_pipeline.ingest_items([item], at)
                news_pipeline.analyze_news_jobs(analyzer=translate, at=at)
                return scanner_engine.process_telegram_outbox()['sent']

        with (patch.dict(os.environ, env), patch('stock_scanner.send_telegram', return_value='sent') as send,
              patch('stock_scanner.settings', return_value={'telegram_enabled': True})):
            self.assertEqual(publish(self.clock), 1)
            initial = self.rows('SELECT id,content_hash FROM scanner_news')
            # Reopen the file-backed database and reload runtime state as on a worker restart.
            scanner_engine.initialize_runtime()
            later = self.clock + timedelta(minutes=107)
            footer = '🔴Source: Example News Terminal \n\n@ExampleFeed'
            self.assertEqual(publish(later, credit=footer), 0)
            self.assertEqual(initial, self.rows('SELECT id,content_hash FROM scanner_news'))
            self.assertIn('Example News Terminal', self.rows('SELECT raw_metadata_json FROM scanner_news_sources')[0]['raw_metadata_json'])
            self.assertEqual(publish(later + timedelta(minutes=1), prefix='Breaking: ', credit='@OtherFeed',
                                     url='https://t.me/otherfeed/77'), 0)
            self.assertEqual(len(self.rows('SELECT id FROM scanner_news')), 2)
            self.assertEqual(len(calls), 1)
            self.assertEqual(send.call_count, 1)
            self.assertEqual(publish(later + timedelta(minutes=2), credit=footer,
                                     text=body.replace('1 billion', '2 billion'),
                                     copy='לפי עדכון חדש החוב של המשקיע היה כשני מיליארד רובלים'), 1)
            self.assertEqual(send.call_count, 2)

    def test_relay_footer_after_upgrade_keeps_legacy_version_and_job(self):
        title = 'City authorities provide an update on the regional power supply'
        body = title + '\nThe region opened 4 facilities.\n'
        original = dict(self.item('telegram_channels', 'https://t.me/examplefeed/81'),
                        title=title, source_excerpt=body + '@ExampleFeed')
        # Simulate an existing version from before credit removal, with no
        # publication receipt. Deployment must not require backfilling hashes.
        legacy = news_pipeline._sha('|'.join(map(news_pipeline._article_title,
                                                 (title, original['source_excerpt']))))[:20]
        with patch.object(news_pipeline, '_event_version', return_value=legacy):
            news_pipeline.ingest_items([original], self.clock)
        with database.get_db_connection() as conn:
            conn.execute("UPDATE scanner_news_jobs SET status='done', attempts=1")
        changed = dict(original, source_excerpt=body + 'Source: Example Terminal\n@ExampleFeed')
        self.assertNotEqual(legacy, news_pipeline._event_version(changed))
        news_pipeline.ingest_items([changed], self.clock + timedelta(minutes=5))
        self.assertEqual(self.rows('SELECT content_hash FROM scanner_news'), [{'content_hash': legacy}])
        self.assertEqual(self.rows('SELECT status,attempts FROM scanner_news_jobs'),
                         [{'status': 'done', 'attempts': 1}])
        corrected = dict(changed, source_excerpt=body + 'Correction: only 3 facilities opened.\n@ExampleFeed')
        news_pipeline.ingest_items([corrected], self.clock + timedelta(minutes=8))
        self.assertEqual(self.rows('SELECT status FROM scanner_news_jobs'), [{'status': 'pending'}])

    def test_relay_suffix_is_not_a_new_event(self):
        first=self.item('telegram_channels','https://t.me/financialjuice/1') | {'title':'Fed changes bank oversight thresholds|FJ'}
        second=self.item('telegram_channels','https://t.me/walterbloomberg/2') | {'title':'FED CHANGES BANK OVERSIGHT THRESHOLDS'}
        news_pipeline.ingest_items([first,second],self.clock)
        self.assertEqual(len(self.rows('SELECT * FROM scanner_news')),1)
        self.assertEqual(len(self.rows('SELECT * FROM scanner_news_sources')),2)

    def test_out_of_order_source_compares_already_alerted_newer_publication(self):
        import news_quality
        news_pipeline.ingest_items([self.item()],self.clock)
        analyzer=lambda rows:[dict(id=r['id'],related=True,title_he='עדכון רשמי',sentiment='neutral',materiality='low',relevance=.9) for r in rows]
        news_pipeline.analyze_news_jobs(analyzer=analyzer,at=self.clock)
        first=self.rows('SELECT id FROM scanner_news')[0]['id']
        news_pipeline.ingest_items([self.item(url='https://example.test/late') | {
            'title':'Company reports a material update','published_at':(self.clock-timedelta(minutes=1)).isoformat()}],self.clock)
        late=self.rows('SELECT * FROM scanner_news WHERE id!=?',(first,))[0]
        self.assertIn(first,[r['id'] for r in news_quality.recent_events(late)])

    def test_historical_quality_repair_does_not_replay_alert(self):
        news_pipeline.ingest_items([self.item()],self.clock)
        conn=database.get_db_connection();conn.execute('UPDATE scanner_news SET quality_version=-2');conn.commit();conn.close()
        result=news_pipeline.analyze_news_jobs(analyzer=lambda rows:[dict(id=r['id'],related=True,title_he='עדכון',
            sentiment='positive',materiality='high',relevance=.99,quality_version=2) for r in rows],at=self.clock)
        self.assertEqual(result['analyzed'],1)
        self.assertEqual(result['alerts'],0)
        self.assertFalse(self.rows('SELECT * FROM scanner_telegram_outbox'))

    def test_legacy_translated_item_is_fully_analyzed_after_verified_watchlist_upgrade(self):
        scanner_engine.set_news_watchlist("INTC", "Intel")
        conn = database.get_db_connection()
        conn.execute("UPDATE scanner_news_watchlist SET created_at=? WHERE ticker='INTC'",
                     ((self.clock - timedelta(minutes=1)).isoformat(),))
        conn.execute("""INSERT INTO scanner_news(
            fingerprint,ticker,scope,title,publisher,url,published_at,analysis_status,fetched_at,
            verified_tickers_json,content_hash,updated_at)
            VALUES('legacy-intc','INTC','watchlist','Intel announces verified update','Publisher',
                   'https://example.test/intc',?,'translated',?,'[\"INTC\"]','v1',?)""",
                     (self.clock.isoformat(), self.clock.isoformat(), self.clock.isoformat()))
        conn.commit(); conn.close()

        def analyzer(rows):
            self.assertEqual(len(rows), 1)
            return [{"id": rows[0]["id"], "related": True, "title_he": "עדכון מאינטל",
                     "summary_he": "אינטל פרסמה עדכון מאומת.", "sentiment": "positive",
                     "materiality": "high", "thesis_effect": "unchanged",
                     "interpretation_he": "עשויה להיות השפעה חיובית, אך קיימת אי־ודאות.",
                     "relevance": .95}]

        first = news_pipeline.analyze_news_jobs(analyzer=analyzer, at=self.clock)
        second = news_pipeline.analyze_news_jobs(analyzer=analyzer, at=self.clock + timedelta(minutes=1))
        self.assertEqual(first["alerts"], 1)
        self.assertEqual(second["alerts"], 0)
        self.assertEqual(self.rows("SELECT analysis_status FROM scanner_news")[0]["analysis_status"], "analyzed")
        alerts = self.rows("SELECT * FROM scanner_telegram_outbox WHERE event_type='watchlist_news'")
        self.assertEqual(len(alerts), 1)
        self.assertIn("INTC", alerts[0]["message"])

    def test_verified_tickers_override_wrong_legacy_ticker_and_low_relevance_never_alerts(self):
        scanner_engine.set_news_watchlist("INTC", "Intel")
        conn = database.get_db_connection()
        conn.execute("UPDATE scanner_news_watchlist SET created_at=? WHERE ticker='INTC'",
                     ((self.clock - timedelta(minutes=1)).isoformat(),))
        conn.execute("""INSERT INTO scanner_news(
            fingerprint,ticker,scope,title,publisher,url,published_at,analysis_status,fetched_at,
            verified_tickers_json,content_hash,updated_at)
            VALUES('wrong-legacy-ticker','INTC','watchlist','AMD-only verified update','Publisher',
                   'https://example.test/amd-only',?,'pending_analysis',?,'[\"AMD\"]','v1',?)""",
                     (self.clock.isoformat(), self.clock.isoformat(), self.clock.isoformat()))
        news_id = conn.execute("SELECT id FROM scanner_news WHERE fingerprint='wrong-legacy-ticker'").fetchone()[0]
        conn.execute("""INSERT INTO scanner_news_jobs(news_id,priority,status,next_attempt_at,created_at,updated_at)
                      VALUES(?,80,'pending',?,?,?)""", (news_id, self.clock.isoformat(), self.clock.isoformat(), self.clock.isoformat()))
        conn.commit(); conn.close()
        result = news_pipeline.analyze_news_jobs(analyzer=lambda rows: [{
            "id": rows[0]["id"], "related": True, "title_he": "עדכון AMD",
            "summary_he": "המידע אומת עבור AMD בלבד.", "sentiment": "positive",
            "materiality": "high", "thesis_effect": "unchanged",
            "interpretation_he": "אין שיוך מאומת ל־INTC.", "relevance": .3,
        }], at=self.clock)
        self.assertEqual(result["alerts"], 0)
        self.assertFalse(self.rows("SELECT * FROM scanner_news_watchlist_alerts"))
        self.assertFalse(self.rows("SELECT * FROM scanner_telegram_outbox WHERE event_type='watchlist_news'"))

    def test_legacy_priority_backfill_requires_a_live_relationship(self):
        conn = database.get_db_connection()
        for index, scope in enumerate(("open_position", "active_signal"), 1):
            conn.execute("""INSERT INTO scanner_news(
                fingerprint,ticker,scope,title,publisher,url,published_at,analysis_status,fetched_at,updated_at)
                VALUES(?,?,?,?,?,?,?,?,?,?)""",
                         (f"orphan-{index}", "INTC", scope, "Orphan legacy item", "Publisher",
                          f"https://example.test/orphan-{index}", self.clock.isoformat(), "translated",
                          self.clock.isoformat(), self.clock.isoformat()))
        conn.commit(); conn.close()
        called = False

        def analyzer(_rows):
            nonlocal called
            called = True
            return []

        result = news_pipeline.analyze_news_jobs(analyzer=analyzer, at=self.clock)
        self.assertFalse(called)
        self.assertEqual(result["analyzed"], 0)
        self.assertFalse(self.rows("SELECT * FROM scanner_news_jobs"))
        self.assertEqual({row["analysis_status"] for row in self.rows("SELECT analysis_status FROM scanner_news")},
                         {"translated"})

    def test_watchlist_does_not_duplicate_open_position_alert(self):
        scanner_engine.set_news_watchlist("AAPL", "Apple")
        self.open_trade()
        news_pipeline.ingest_items([self.item("yahoo_priority", "https://example.test/aapl-watched", "AAPL")], self.clock)
        result = news_pipeline.analyze_news_jobs(analyzer=lambda rows: [{"id": rows[0]["id"], "related": True,
            "summary_he": "עדכון.", "sentiment": "negative", "materiality": "medium",
            "thesis_effect": "weakens", "interpretation_he": "ייתכן סיכון.", "relevance": .9}], at=self.clock)
        self.assertEqual(result["alerts"], 1)
        self.assertEqual(len(self.rows("SELECT * FROM scanner_telegram_outbox WHERE event_type='position_news'")), 1)
        self.assertFalse(self.rows("SELECT * FROM scanner_telegram_outbox WHERE event_type='watchlist_news'"))

    def test_watchlist_remove_stops_collection_and_alerting(self):
        scanner_engine.set_news_watchlist("NVDA", "NVIDIA")
        scanner_engine.set_news_watchlist("NVDA", enabled=False)
        selected, _, _ = news_pipeline._priority_tickers(20, {})
        self.assertNotIn(("NVDA", "NVIDIA"), selected)
        dashboard = scanner_engine.dashboard_payload()
        self.assertFalse(dashboard["news_watchlist"])

    def test_closed_position_does_not_receive_new_dedicated_news_alert(self):
        self.open_trade()
        trade = self.rows("SELECT * FROM scanner_trades WHERE is_shadow=0")[0]
        scanner_engine.process_bar("AAPL", {"at": (self.clock + timedelta(minutes=5)).isoformat(),
                                              "open": trade["current_stop"] - 1,
                                              "high": trade["current_stop"] - .5,
                                              "low": trade["current_stop"] - 2,
                                              "close": trade["current_stop"] - 1})
        self.assertEqual(self.rows("SELECT status FROM scanner_news_schedule WHERE ticker='AAPL'")[0]["status"], "closed")
        item = {**self.item("yahoo_priority", "https://example.test/later", "AAPL"),
                "published_at": (self.clock + timedelta(minutes=10)).isoformat()}
        news_pipeline.ingest_items([item], self.clock + timedelta(minutes=10))
        self.assertFalse(self.rows("SELECT * FROM scanner_trade_news"))
        result = news_pipeline.analyze_news_jobs(
            analyzer=lambda rows: [{"id": rows[0]["id"], "related": True, "title_he": "עדכון",
                                    "summary_he": "פורסם עדכון מהותי.", "sentiment": "negative",
                                    "materiality": "high", "thesis_effect": "weakens",
                                    "interpretation_he": "השפעה אפשרית שלילית.", "relevance": .9}],
            at=self.clock + timedelta(minutes=10))
        # Closing the trade stops dedicated position alerts. The same verified,
        # high-quality item may still qualify for the independent stock-news topic.
        self.assertEqual(result["alerts"], 1)
        self.assertFalse(self.rows("SELECT * FROM scanner_telegram_outbox WHERE event_type='position_news'"))
        self.assertEqual(len(self.rows("SELECT * FROM scanner_telegram_outbox WHERE event_type='stock_news'")), 1)

    def test_six_hour_review_reuses_cache_and_partial_position_remains_scheduled(self):
        self.open_trade()
        trade = self.rows("SELECT * FROM scanner_trades WHERE is_shadow=0")[0]
        scanner_engine.set_active_strategy("staged")  # current trade snapshot remains single
        conn = database.get_db_connection()
        conn.execute("UPDATE scanner_news_schedule SET next_due_at=? WHERE ticker='AAPL'", (self.clock.isoformat(),))
        conn.commit(); conn.close()
        fake = {"items": [], "coverage": "open ticker checked", "checkpoint": {"candidate_offset": 0}}
        with patch.object(news_pipeline, "_fetch_yahoo_priority", return_value=fake):
            result = news_pipeline.run_position_summary_cycle(self.clock)
        self.assertEqual(result["checked"], 1)
        schedule = self.rows("SELECT * FROM scanner_news_schedule WHERE ticker='AAPL'")[0]
        self.assertEqual(schedule["status"], "no_new")
        self.assertGreater(news_pipeline._parse_time(schedule["next_due_at"]), self.clock + timedelta(hours=5, minutes=59))
        self.assertEqual(self.rows("SELECT strategy FROM scanner_trades WHERE id=?", (trade["id"],))[0]["strategy"], "single")

    def test_six_hour_review_preserves_last_success_during_provider_backoff(self):
        self.open_trade()
        conn = database.get_db_connection()
        conn.execute("UPDATE scanner_news_schedule SET next_due_at=?,last_success_at=? WHERE ticker='AAPL'",
                     (self.clock.isoformat(), (self.clock - timedelta(hours=6)).isoformat()))
        conn.execute("UPDATE scanner_news_providers SET status='rate_limited',next_check_at=? WHERE provider='yahoo_priority'",
                     ((self.clock + timedelta(hours=1)).isoformat(),))
        conn.commit(); conn.close()
        with patch.object(news_pipeline, "_fetch_yahoo_priority") as fetch:
            result = news_pipeline.run_position_summary_cycle(self.clock)
        fetch.assert_not_called()
        self.assertTrue(result["errors"])
        schedule = self.rows("SELECT * FROM scanner_news_schedule WHERE ticker='AAPL'")[0]
        self.assertEqual(schedule["status"], "error")
        self.assertEqual(news_pipeline._parse_time(schedule["last_success_at"]), self.clock - timedelta(hours=6))

    def test_provider_failure_is_not_no_news_and_collection_never_calls_price_monitor(self):
        def failed(state, at):
            raise RuntimeError("provider unavailable")

        with patch.object(scanner_engine, "monitor_prices") as prices:
            result = news_pipeline.run_feed_cycle({"federal_reserve": failed}, self.clock, force=True)
        prices.assert_not_called()
        self.assertTrue(result["errors"])
        provider = self.rows("SELECT * FROM scanner_news_providers WHERE provider='federal_reserve'")[0]
        self.assertEqual(provider["status"], "error")
        self.assertNotEqual(provider["status"], "no_new")

    def test_rss_parser_records_original_publication_and_headline_only_scope(self):
        xml = b"""<rss><channel><item><title>Official release</title><link>https://official.test/item?utm_source=x</link>
        <pubDate>Mon, 14 Sep 2026 12:00:00 GMT</pubDate><description>Official summary</description></item></channel></rss>"""
        rows = news_pipeline._rss_items(xml, "official", "Official Publisher", "market")
        self.assertEqual(rows[0]["url"], "https://official.test/item")
        self.assertEqual(rows[0]["publisher"], "Official Publisher")
        self.assertTrue(rows[0]["headline_only"])
        self.assertEqual(news_pipeline._parse_time(rows[0]["published_at"]), self.clock)

    def test_ftc_uses_configured_operator_identity_without_changing_feed_contract(self):
        xml = b"""<rss><channel><item><title>FTC announces settlement</title>
        <link>https://www.ftc.gov/news-events/news/press-releases/test</link>
        <pubDate>Mon, 14 Sep 2026 12:00:00 GMT</pubDate>
        <description>Official release excerpt.</description></item></channel></rss>"""
        url = "https://www.ftc.gov/feeds/press-release.xml"
        state = {"checkpoint_json": json.dumps({"feeds": {url: {"etag": "previous"}}})}
        with patch.dict(os.environ, {"NEWS_SEC_USER_AGENT": "AI-Trader test test@example.com"}), \
             patch.object(news_pipeline, "_request", return_value=(xml, {"etag": "current"})) as request:
            result = news_pipeline._fetch_ftc(state, self.clock)
        self.assertEqual(request.call_count, 3)
        self.assertEqual(request.call_args_list[0].args, (url, {"etag": "previous"},
                                                        "AI-Trader test test@example.com"))
        self.assertTrue(all(call.args[2] == "AI-Trader test test@example.com"
                            for call in request.call_args_list))
        self.assertTrue(all(call.args[0].startswith("https://www.ftc.gov/feeds/")
                            for call in request.call_args_list))
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["errors"], [])
        self.assertEqual(result["checkpoint"]["feeds"][url]["etag"], "current")
        self.assertIsNone(result["checkpoint"]["feeds"][url]["error"])
        self.assertEqual(result["items"][0]["publisher"], "U.S. Federal Trade Commission (FTC)")
        self.assertEqual(news_pipeline._parse_time(result["items"][0]["published_at"]), self.clock)
        self.assertFalse(self.rows("SELECT id FROM scanner_news"))
        self.assertFalse(self.rows("SELECT id FROM scanner_telegram_outbox"))

    def test_ftc_without_operator_identity_retains_generic_fallback(self):
        with patch.dict(os.environ, {"NEWS_SEC_USER_AGENT": ""}), \
             patch.object(news_pipeline, "_request", return_value=(None, {"etag": "unchanged"})) as request:
            result = news_pipeline._fetch_ftc({}, self.clock)
        self.assertEqual(request.call_count, 3)
        self.assertTrue(all(call.args[2] == news_pipeline.OFFICIAL_USER_AGENT
                            for call in request.call_args_list))
        self.assertEqual(result["status"], "not_modified")
        self.assertEqual(result["items"], [])

    def test_news_only_resumes_fresh_jobs_without_spending_attempts(self):
        from ai_routing import LocalUnavailable

        env = {'AI_TRADER_OPERATION_MODE': 'news_only',
               'STOCK_SCANNER_GENERAL_NEWS_MAX_AGE_HOURS': '6',
               'STOCK_SCANNER_NEWS_ANALYSIS_MAX_ATTEMPTS': '1'}
        returned = self.clock + timedelta(days=2)
        fresh = {**self.item('yahoo_priority', 'https://example.test/today', 'NVDA'),
                 'title': 'Nvidia confirms a new supply contract',
                 'published_at': returned.isoformat()}
        old = {**self.item('yahoo_priority', 'https://example.test/weekend', 'NVDA'),
               'title': 'Nvidia announces a historical expansion',
               'published_at': self.clock.isoformat()}
        during = returned - timedelta(hours=1)
        still_fresh = {**self.item('yahoo_priority', 'https://example.test/still-fresh', 'NVDA'),
                       'title': 'Nvidia confirms an investment in a new facility',
                       'published_at': during.isoformat()}
        with patch.dict(os.environ, env):
            news_pipeline.ingest_items([old], self.clock)
            with patch('news_evidence.review', side_effect=LocalUnavailable('offline')):
                for _ in range(3):
                    result = news_pipeline.analyze_news_jobs(at=self.clock)
                    self.assertTrue(result['deferred'])
            self.assertEqual(self.rows('SELECT status,attempts FROM scanner_news_jobs'),
                             [{'status': 'pending', 'attempts': 0}])
            news_pipeline.ingest_items([still_fresh], during)
            with patch('news_evidence.review', side_effect=LocalUnavailable('still offline')):
                self.assertTrue(news_pipeline.analyze_news_jobs(at=during)['deferred'])
            news_pipeline.ingest_items([fresh], returned)
            calls = []

            def ready(rows):
                calls.extend(row['title'] for row in rows)
                return self.strong_analyzer(rows)

            result = news_pipeline.analyze_news_jobs(analyzer=ready, at=returned)
            self.assertEqual(result['analyzed'], 2)
            self.assertCountEqual(calls, [still_fresh['title'], fresh['title']])
            self.assertEqual(self.rows('SELECT status,attempts FROM scanner_news_jobs ORDER BY id'),
                             [{'status': 'stale_skipped', 'attempts': 0},
                              {'status': 'done', 'attempts': 1},
                              {'status': 'done', 'attempts': 1}])

    def test_busy_local_admission_leaves_legacy_job_pending(self):
        from ai_routing import LocalBusy

        item = self.item('yahoo_priority', 'https://example.test/busy', 'NVDA')
        news_pipeline.ingest_items([item], self.clock)
        with patch('news_evidence.review', side_effect=LocalBusy('local_inference_busy')):
            result = news_pipeline.analyze_news_jobs(at=self.clock)

        self.assertTrue(result['deferred'])
        self.assertEqual(result['errors'], [])
        self.assertEqual(self.rows('SELECT status,attempts FROM scanner_news_jobs'),
                         [{'status': 'pending', 'attempts': 0}])

    def test_local_context_capacity_keeps_normal_retry_policy(self):
        from ai_routing import LocalUnavailable
        env = {'AI_TRADER_OPERATION_MODE': 'news_only', 'STOCK_SCANNER_NEWS_ANALYSIS_MAX_ATTEMPTS': '1'}
        with patch.dict(os.environ, env):
            news_pipeline.ingest_items([self.item('yahoo_priority', 'https://example.test/capacity')], self.clock)
            capacity = LocalUnavailable('fixture', reason='local_context_capacity')
            with patch('news_evidence.review', side_effect=capacity):
                result = news_pipeline.analyze_news_jobs(at=self.clock)
        self.assertFalse(result.get('deferred'))
        self.assertEqual(self.rows('SELECT status,attempts FROM scanner_news_jobs'),
                         [{'status': 'failed', 'attempts': 1}])

    def test_atom_uses_original_published_time_and_skips_missing_timestamp(self):
        atom = b"""<feed xmlns="http://www.w3.org/2005/Atom">
        <entry><title>Old official release</title><link href="https://official.test/old"/>
        <published>2026-09-04T07:51:08.21-04:00</published><updated>2026-09-17T12:00:00Z</updated>
        <content>Official release excerpt.</content></entry>
        <entry><title>Undated item</title><link href="https://official.test/unknown"/></entry></feed>"""
        rows = news_pipeline._rss_items(atom, "bls", "BLS", "market")
        self.assertEqual(len(rows), 1)
        self.assertEqual(news_pipeline._parse_time(rows[0]["published_at"]),
                         datetime(2026, 9, 4, 11, 51, 8, 210000, tzinfo=UTC))
        self.assertEqual(news_pipeline.ingest_items(rows, self.clock)["inserted"], 0)

    def test_corrected_official_date_marks_previously_misdated_archive_stale(self):
        wrong = {**self.item("bls", "https://official.test/old"),
                 "published_at": self.clock.isoformat()}
        news_pipeline.ingest_items([wrong], self.clock)
        corrected = {**wrong, "published_at": (self.clock - timedelta(days=10)).isoformat()}
        changed = news_pipeline._reconcile_source_publication_times("bls", [corrected], self.clock)
        self.assertEqual(changed, 1)
        row = self.rows("SELECT * FROM scanner_news")[0]
        self.assertEqual(row["analysis_status"], "stale_skipped")
        self.assertEqual(self.rows("SELECT status FROM scanner_news_jobs")[0]["status"], "stale_skipped")

    def test_bls_tracks_each_feed_cache_and_reports_partial_failure_as_degraded(self):
        xml = b"""<rss><channel><item><title>Official CPI release</title>
        <link>https://bls.example.test/cpi</link><pubDate>Mon, 14 Sep 2026 12:00:00 GMT</pubDate>
        </item></channel></rss>"""

        def request(url, state, user_agent):
            if "empsit" in url:
                return None, {"etag": "employment-v1", "last_modified": "", "not_modified": True}
            if "cpi" in url:
                raise TimeoutError("timed out")
            return xml, {"etag": "jolts-v2", "last_modified": "Mon, 14 Sep 2026 11:00:00 GMT",
                         "not_modified": False}

        with patch.object(news_pipeline, "_request", side_effect=request):
            result = news_pipeline.run_feed_cycle({"bls": news_pipeline._fetch_bls}, self.clock, force=True)
        self.assertEqual(result["providers"]["bls"]["status"], "degraded")
        provider = self.rows("SELECT * FROM scanner_news_providers WHERE provider='bls'")[0]
        checkpoint = json.loads(provider["checkpoint_json"])
        self.assertEqual(provider["status"], "degraded")
        self.assertEqual(provider["last_received_count"], 1)
        self.assertEqual(provider["last_ingested_count"], 1)
        self.assertIn("empsit.rss", " ".join(checkpoint["feeds"]))
        self.assertIn("cpi.rss", " ".join(checkpoint["feeds"]))
        self.assertEqual(checkpoint["feeds"]["https://www.bls.gov/feed/cpi.rss"]["error"], "TimeoutError")

    def test_malformed_rss_endpoint_does_not_discard_a_valid_sibling_feed(self):
        valid = b"""<rss><channel><item><title>Valid release</title>
        <link>https://official.test/valid</link><pubDate>Mon, 14 Sep 2026 12:00:00 GMT</pubDate>
        </item></channel></rss>"""
        feeds = (("https://official.test/broken.xml", "Broken"),
                 ("https://official.test/valid.xml", "Valid"))

        def request(url, state, user_agent):
            body = b"<not-closed" if "broken" in url else valid
            return body, {"etag": url, "last_modified": "", "not_modified": False}

        with patch.object(news_pipeline, "_request", side_effect=request):
            result = news_pipeline._fetch_rss_collection({}, "test_official", feeds, "test-agent",
                                                         self.clock, "test coverage", "macro")
        self.assertEqual(result["status"], "degraded")
        self.assertEqual(len(result["items"]), 1)
        self.assertEqual(len(result["errors"]), 1)

    def test_failed_due_source_does_not_mark_other_fresh_sources_failed(self):
        from scanner_engine import set_service_status

        news_pipeline.initialize_providers(self.clock)
        with database.get_db_connection() as conn:
            conn.execute("UPDATE scanner_news_providers SET next_check_at=? WHERE provider='sec_edgar'",
                         ((self.clock - timedelta(seconds=1)).isoformat(),))
            conn.execute("""UPDATE scanner_news_providers SET status='not_modified',
                last_success_at=?,next_check_at=? WHERE provider='federal_reserve'""",
                (self.clock.isoformat(), (self.clock + timedelta(minutes=5)).isoformat()))

        def sec_timeout(state, at):
            raise requests.exceptions.Timeout('sec_response_deadline')

        with patch('scanner_engine.set_service_status', wraps=set_service_status) as report:
            news_pipeline.run_feed_cycle({
                'sec_edgar': sec_timeout, 'federal_reserve': lambda state, at: self.fail('source checked before its cadence'),
            }, self.clock)
        self.assertEqual(report.call_args.args[:2], ('news_feed', 'degraded'))
        self.assertFalse(report.call_args.kwargs['success'])

    def test_sec_atom_deadline_keeps_independent_submissions(self):
        cik = '0000320193'
        recent = {'accessionNumber': ['0000320193-26-000001'],
                  'acceptanceDateTime': ['2026-09-14T12:00:00Z'],
                  'primaryDocument': ['report.htm'], 'form': ['8-K']}
        with patch.dict(os.environ, {'NEWS_SEC_USER_AGENT': 'AI-Trader test test@example.com'}), \
             patch.object(news_pipeline, '_sec_ticker_map', return_value={cik: ['AAPL']}), \
             patch.object(news_pipeline, '_sec_priority_ciks', return_value=([cik], 1)), \
             patch.object(news_pipeline, '_sec_request', side_effect=[
                 requests.exceptions.Timeout('sec_response_deadline'),
                 (json.dumps({'name': 'Apple Inc.', 'filings': {'recent': recent}}).encode(), {'etag': 'submission'}),
             ]):
            result = news_pipeline._fetch_sec({'etag': 'prior-atom'}, self.clock)
        self.assertEqual(result['status'], 'degraded')
        self.assertEqual(result['errors'], ['edgar_current:Timeout'])
        self.assertEqual(len(result['items']), 1)
        self.assertEqual(result['checkpoint']['submissions'][cik]['last_accession'], '0000320193-26-000001')
        self.assertNotIn('etag', result)

    def test_sec_cooldown_does_not_block_submissions_or_discard_collected_rows(self):
        first, second = '0000320193', '0000789019'
        state = {'checkpoint_json': json.dumps({
            'edgar_current_retry_at': (self.clock + timedelta(minutes=5)).isoformat(),
            'cik_offset': 4,
        })}
        filing = {'accessionNumber': ['0000320193-26-000001'],
                  'acceptanceDateTime': ['2026-09-14T12:00:00Z'],
                  'primaryDocument': ['report.htm'], 'form': ['8-K']}
        with patch.dict(os.environ, {'NEWS_SEC_USER_AGENT': 'AI-Trader test test@example.com'}), \
             patch.object(news_pipeline, '_sec_ticker_map', return_value={first: ['AAPL'], second: ['MSFT']}), \
             patch.object(news_pipeline, '_sec_priority_ciks', return_value=([first, second], 6)), \
             patch.object(news_pipeline, '_sec_request', side_effect=[
                 (json.dumps({'name': 'Apple Inc.', 'filings': {'recent': filing}}).encode(), {}),
                 news_pipeline.ProviderRateLimited('SEC temporarily unavailable', 900),
             ]) as fetch:
            result = news_pipeline._fetch_sec(state, self.clock)
        self.assertEqual(fetch.call_count, 2)
        self.assertTrue(all('data.sec.gov/submissions/' in call.args[0] for call in fetch.call_args_list))
        self.assertEqual(result['retry_seconds'], 900)
        self.assertEqual(result['checkpoint']['cik_offset'], 4)
        self.assertEqual(len(result['items']), 1)
        self.assertEqual(result['status'], 'degraded')

    def test_sec_submissions_checkpoint_overlap_and_accession_dedupe_survive_cycles(self):
        cik = "0000320193"
        filings = [{"accession": "0000320193-26-000001", "minute": "00"}]

        def sec_request(url, state, user_agent):
            if "getcurrent" in url:
                return b'<feed xmlns="http://www.w3.org/2005/Atom"></feed>', {
                    "etag": "feed-v1", "last_modified": "", "not_modified": False}
            recent = {
                "accessionNumber": [item["accession"] for item in filings],
                "acceptanceDateTime": [f"2026-09-14T12:{item['minute']}:00Z" for item in filings],
                "filingDate": ["2026-09-14" for _ in filings],
                "primaryDocument": ["report.htm" for _ in filings],
                "primaryDocDescription": ["Current report" for _ in filings],
                "form": ["8-K" for _ in filings],
            }
            return json.dumps({"name": "Apple Inc.", "filings": {"recent": recent}}).encode(), {
                "etag": f"cik-v{len(filings)}", "last_modified": "", "not_modified": False}

        with patch.dict(os.environ, {"NEWS_SEC_USER_AGENT": "AI-Trader test test@example.com",
                                     "STOCK_SCANNER_SEC_REQUEST_GAP_SECONDS": "0"}, clear=False), \
             patch.object(news_pipeline, "_sec_ticker_map", return_value={cik: ["AAPL"]}), \
             patch.object(news_pipeline, "_sec_priority_ciks",
                          side_effect=lambda mapping, checkpoint, limit: ([cik], 0)), \
             patch.object(news_pipeline, "_sec_request", side_effect=sec_request):
            first = news_pipeline.run_feed_cycle({"sec_edgar": news_pipeline._fetch_sec}, self.clock, force=True)
            second = news_pipeline.run_feed_cycle({"sec_edgar": news_pipeline._fetch_sec},
                                                  self.clock + timedelta(minutes=5), force=True)
            filings.insert(0, {"accession": "0000320193-26-000002", "minute": "06"})
            third = news_pipeline.run_feed_cycle({"sec_edgar": news_pipeline._fetch_sec},
                                                 self.clock + timedelta(minutes=7), force=True)
        self.assertEqual(first["items_inserted"], 1)
        self.assertEqual(second["items_inserted"], 0)
        self.assertEqual(third["items_inserted"], 1)
        self.assertEqual(len(self.rows("SELECT * FROM scanner_news WHERE provider='sec_edgar'")), 2)
        provider = self.rows("SELECT checkpoint_json FROM scanner_news_providers WHERE provider='sec_edgar'")[0]
        checkpoint = json.loads(provider["checkpoint_json"])
        self.assertEqual(checkpoint["submissions"][cik]["last_accession"], "0000320193-26-000002")

    def test_official_industry_news_can_reach_general_bulletins(self):
        self.assertTrue({"fda", "ftc", "doj", "eia"}.issubset(news_pipeline.PROVIDERS))
        official = {**self.item("fda", "https://www.fda.gov/news-events/press-announcements/example"),
                    "news_category": "industry"}
        news_pipeline.ingest_items([official], self.clock)
        result = news_pipeline.analyze_news_jobs(analyzer=lambda rows: [{
            "id": rows[0]["id"], "related": True, "title_he": "עדכון FDA",
            "summary_he": "פורסם עדכון רשמי.", "sentiment": "mixed", "materiality": "high",
            "thesis_effect": "unchanged", "interpretation_he": "השפעה אפשרית לא ברורה.",
            "relevance": .99,
        }], at=self.clock)
        self.assertEqual(result["alerts"], 1)
        self.assertEqual(len(self.rows("SELECT * FROM scanner_telegram_outbox WHERE event_type='market_news'")), 1)
        self.assertEqual(self.rows("SELECT news_category FROM scanner_news")[0]["news_category"], "industry")

    @patch.dict(os.environ, {"NEWS_EVENTS_RUNTIME": "false", "AI_TRADER_OPERATION_MODE": "paper",
                             "STOCK_SCANNER_NEWS_ANALYSIS_MAX_ATTEMPTS": "2"})
    def test_stale_analysis_exception_does_not_overwrite_correction(self):
        from unittest.mock import Mock

        item = self.item()
        corrected_at = self.clock + timedelta(seconds=1)
        news_pipeline.ingest_items([item], self.clock)
        original = self.rows("SELECT content_hash FROM scanner_news")[0]["content_hash"]

        def revise_then_fail(_rows):
            news_pipeline.ingest_items([dict(item, source_excerpt="Corrected source metadata.")], corrected_at)
            raise RuntimeError("obsolete inference")

        model = Mock(side_effect=revise_then_fail)
        with patch.object(scanner_engine, "set_service_status") as health:
            result = news_pipeline.analyze_news_jobs(at=self.clock, analyzer=model)
        model.assert_called_once()
        row = self.rows("""SELECT n.content_hash,n.analysis_status,n.analysis_error,j.status,
            j.attempts,j.last_error,j.next_attempt_at FROM scanner_news n
            JOIN scanner_news_jobs j ON j.news_id=n.id""")[0]
        self.assertNotEqual(row.pop("content_hash"), original)
        self.assertEqual(row, dict(analysis_status="pending_analysis", analysis_error=None,
                                   status="pending", attempts=0, last_error=None,
                                   next_attempt_at=news_pipeline._z(corrected_at)))
        self.assertEqual(result, dict(analyzed=0, alerts=0, errors=[]))
        health.assert_not_called()
        self.assertFalse(self.rows("SELECT id FROM scanner_telegram_outbox"))

    def test_malformed_ai_batch_retries_without_publishing_or_losing_news(self):
        news_pipeline.ingest_items([self.item()], self.clock)

        def malformed(_rows):
            raise json.JSONDecodeError("truncated response", "{", 1)

        failed = news_pipeline.analyze_news_jobs(analyzer=malformed, at=self.clock)
        self.assertEqual(failed["analyzed"], 0)
        self.assertEqual(failed["alerts"], 0)
        self.assertEqual(self.rows("SELECT status FROM scanner_news_jobs")[0]["status"], "retry")
        self.assertEqual(self.rows("SELECT analysis_status FROM scanner_news")[0]["analysis_status"], "analysis_error")

        recovered = news_pipeline.analyze_news_jobs(
            analyzer=lambda rows: [{"id": rows[0]["id"], "related": True, "title_he": "עדכון",
                                    "summary_he": "תקציר זהיר.", "sentiment": "neutral",
                                    "materiality": "low", "thesis_effect": "unchanged",
                                    "interpretation_he": "השפעה לא ברורה.", "relevance": .5}],
            at=self.clock + timedelta(minutes=2))
        self.assertEqual(recovered["analyzed"], 1)
        self.assertEqual(self.rows("SELECT status FROM scanner_news_jobs")[0]["status"], "done")

    def test_local_completion_503_defers_only_affected_article_across_cycles(self):
        from ai_routing import LocalUnavailable

        with patch.dict(os.environ, {'AI_TRADER_OPERATION_MODE': 'news_only'}):
            news_pipeline.ingest_items([self.item()], self.clock)

            rejected = LocalUnavailable('local unavailable', reason='local_transport_failed')
            rejected.local_completion_503 = True
            with patch('news_evidence.review', side_effect=rejected):
                outcome = news_pipeline.analyze_news_jobs(analyzer=news_pipeline._default_analyzer, at=self.clock)
            self.assertTrue(outcome['deferred'])
            job = self.rows('SELECT * FROM scanner_news_jobs')[0]
            self.assertEqual((job['status'], job['attempts']), ('pending', 0))
            self.assertEqual(job['last_error'], 'local_completion_503_deferred')
            self.assertEqual(job['next_attempt_at'], news_pipeline._z(self.clock + timedelta(minutes=30)))

            with patch('news_evidence.review') as review:
                news_pipeline.analyze_news_jobs(analyzer=news_pipeline._default_analyzer,
                                                at=self.clock + timedelta(minutes=5))
            review.assert_not_called()

    def test_news_only_never_sends_expired_legacy_headlines_to_model(self):
        from datetime import datetime, timezone

        now = datetime.now(timezone.utc)
        with database.get_db_connection() as conn:
            for index, published in enumerate((now - timedelta(days=30), now - timedelta(minutes=5))):
                conn.execute("""INSERT INTO scanner_news(fingerprint,scope,title,publisher,url,published_at,
                    analysis_status,fetched_at) VALUES(?,?,?,?,?,?,?,?)""",
                    (f'legacy-age-{index}', 'market', f'Headline {index}', 'Source',
                     f'https://example.test/{index}', published.isoformat(), 'pending_translation', now.isoformat()))
        with patch.dict(os.environ, {'AI_TRADER_OPERATION_MODE': 'news_only'}), patch.object(
                scanner_engine, '_ollama_json', return_value={'1': 'כותרת'}) as model:
            self.assertEqual(scanner_engine.translate_pending_news(), 1)
            self.assertEqual(model.call_args.args[1], {'1': 'Headline 1'})
            self.assertEqual(scanner_engine.translate_pending_news(), 0)
        model.assert_called_once()
        self.assertEqual(self.rows("SELECT analysis_status FROM scanner_news WHERE fingerprint='legacy-age-0'")[0]
                         ['analysis_status'], 'pending_translation')

    def test_legacy_headline_translation_uses_small_ollama_batches(self):
        conn = database.get_db_connection()
        for index in range(7):
            conn.execute("""INSERT INTO scanner_news(fingerprint,scope,title,publisher,url,published_at,
                            analysis_status,fetched_at) VALUES(?,?,?,?,?,?,?,?)""",
                         (f"legacy-{index}", "market", f"Headline {index}", "Market feed",
                          f"https://example.test/{index}", self.clock.isoformat(),
                          "pending_translation", self.clock.isoformat()))
        conn.commit(); conn.close()
        batch_sizes = []

        def translate(_system, headlines, _predict, **options):
            batch_sizes.append(len(headlines))
            self.assertEqual(set(options["schema"]["properties"]), set(headlines))
            self.assertEqual(set(headlines), {str(i) for i in range(1, len(headlines) + 1)})
            return {slot: "כותרת בעברית" for slot in headlines}

        with patch.object(scanner_engine, "_ollama_json", side_effect=translate):
            self.assertEqual(scanner_engine.translate_pending_news(), 5)
            self.assertEqual(scanner_engine.translate_pending_news(), 2)
        self.assertEqual(batch_sizes, [5, 2])
        self.assertEqual(len(self.rows("SELECT id FROM scanner_news WHERE analysis_status='translated'")), 7)

    def test_legacy_translation_rejects_unknown_slots_and_preserves_a_concurrent_title_edit(self):
        from jsonschema import ValidationError
        with database.get_db_connection() as conn:
            conn.execute("""INSERT INTO scanner_news(fingerprint,scope,title,publisher,url,published_at,
                            analysis_status,fetched_at) VALUES (?,?,?,?,?,?,?,?)""",
                         ("legacy", "market", "Old title", "Market feed", "https://example.test/original",
                          self.clock.isoformat(), "pending_translation", self.clock.isoformat()))
        row = self.rows("SELECT id FROM scanner_news")[0]
        with patch.object(scanner_engine, "_ollama_json", return_value={"2": "כותרת בעברית"}), self.assertRaises(ValidationError):
            scanner_engine.translate_pending_news()

        def translate(_system, headlines, _predict, **_options):
            self.assertEqual(headlines, {"1": "Old title"})
            with database.get_db_connection() as conn:
                conn.execute("UPDATE scanner_news SET title=? WHERE id=?", ("Corrected title", row["id"]))
            return {"1": "כותרת בעברית"}

        with patch.object(scanner_engine, "_ollama_json", side_effect=translate):
            self.assertEqual(scanner_engine.translate_pending_news(), 0)
        actual = self.rows("SELECT title,summary_he,analysis_status FROM scanner_news")[0]
        self.assertEqual(actual["title"], "Corrected title")
        self.assertIsNone(actual["summary_he"])
        self.assertEqual(actual["analysis_status"], "pending_translation")


if __name__ == "__main__":
    unittest.main()
