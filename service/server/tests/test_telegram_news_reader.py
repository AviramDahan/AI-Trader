import asyncio
import json
import os
import sys
from pathlib import Path
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import telegram_news_reader as reader

NOW = datetime(2026, 9, 25, 10, tzinfo=timezone.utc)


def message(number=10, age=0, text='Economic news'):
    return SimpleNamespace(id=number, date=NOW-timedelta(hours=age), message=text, action=None)


def client():
    return SimpleNamespace(get_entity=AsyncMock(return_value=SimpleNamespace(broadcast=True, username='channel')),
                           get_messages=AsyncMock(return_value=[message()]))


def test_allowlist_normalizes_and_rejects_private_identifiers():
    with patch.dict(os.environ, TELEGRAM_NEWS_SOURCE_CHANNELS='@FinancialJuice,financialjuice,WalterBloomberg'):
        assert reader.channel_names() == ['financialjuice', 'walterbloomberg']
    with patch.dict(os.environ, TELEGRAM_NEWS_SOURCE_CHANNELS='financialjuice,WalterBloomberg,WatcherGuru'):
        assert reader.channel_names() == ['financialjuice','walterbloomberg','watcherguru']
    for invalid in ('', '+972123456789', 'https://t.me/channel', '-100123456'):
        with patch.dict(os.environ, TELEGRAM_NEWS_SOURCE_CHANNELS=invalid), pytest.raises(ValueError):
            reader.channel_names()


def test_no_stale_future_empty_or_service_messages():
    for msg in (message(age=7), message(age=-1), message(text='')):
        assert reader.message_item(msg, 'channel', NOW) is None
    msg = message(); msg.action = object()
    assert reader.message_item(msg, 'channel', NOW) is None
    item = reader.message_item(message(), 'channel', NOW)
    assert item['tickers'] == []
    assert item['url'] == 'https://t.me/channel/10'


def test_bootstrap_then_restart_uses_persisted_cursor():
    fake = client()
    fake.get_messages.return_value = [message(11), message(10, age=2)]
    first = asyncio.run(reader.collect(fake, {}, NOW, ['channel']))
    assert len(first['items']) == 1
    assert first['checkpoint']['channels']['channel']['last_id'] == 11
    fake.get_messages.return_value = []
    second = asyncio.run(reader.collect(fake, {'checkpoint_json': json.dumps(first['checkpoint'])}, NOW, ['channel']))
    assert second['items'] == []
    assert fake.get_messages.call_args.kwargs == {'limit': 50, 'min_id': 11, 'reverse': True}


@pytest.mark.parametrize('group', [None, 123])
def test_deferred_trump_media_does_not_block_new_posts_and_retries_after_restart(group):
    import trump_telegram_channel as source
    import trump_truth_posts

    fake = client()
    boundary = (NOW - timedelta(hours=1)).isoformat()
    media = message(10)
    media.peer_id = SimpleNamespace(channel_id=source.CHANNEL_ID)
    media.document = object()
    media.grouped_id = group
    newer = message(12)
    newer.peer_id = media.peer_id
    page = [media]
    if group is not None:
        member = message(11)
        member.peer_id = media.peer_id
        member.document = object()
        member.grouped_id = group
        page.append(member)
    page.append(newer)
    fake.get_messages.side_effect = [page, [], media]
    state = {'checkpoint_json': json.dumps({'channels': {
        source.CHANNEL: {'last_id': 9, 'trump_activation': boundary}
    }})}
    with patch.dict(os.environ, TELEGRAM_TRUMP_SOURCE=source.SELECTOR), patch.multiple(
        trump_truth_posts, enabled=lambda: True, activation=lambda: boundary,
        valid_entity=lambda _: True,
    ), patch('database.get_db_connection') as connect, patch.object(
        reader, '_acquire_media', new_callable=AsyncMock,
    ) as acquire:
        connect.return_value.__enter__.return_value.execute.return_value.fetchone.return_value = None
        acquire.side_effect = [(None, 'media_deferred', 10), ({'relay_message_id': 10}, None, 11)]
        first = asyncio.run(reader.collect(fake, state, NOW, [source.CHANNEL]))
        checkpoint = first['checkpoint']['channels'][source.CHANNEL]
        assert [item['relay_message_id'] for item in first['items']] == [12]
        assert checkpoint['last_id'] == 12
        assert [item['id'] for item in checkpoint['deferred_media']] == [10]
        assert first['status'] == 'degraded'
        later = NOW + timedelta(minutes=5)
        second = asyncio.run(reader.collect(fake, {'checkpoint_json': json.dumps(first['checkpoint'])},
                                            later, [source.CHANNEL]))
        assert [item['relay_message_id'] for item in second['items']] == [10]
        assert second['checkpoint']['channels'][source.CHANNEL]['last_id'] == 12
        assert second['checkpoint']['channels'][source.CHANNEL]['deferred_media'] == []
        assert acquire.await_count == 2


def test_failure_preserves_cursor_and_other_channel_continues():
    fake = client()
    class Flood(Exception):
        seconds = 600
    fake.get_entity.side_effect = [Flood(), SimpleNamespace(broadcast=True, username='goodchannel')]
    state = {'checkpoint_json': json.dumps({'channels': {'badchannel': {'last_id': 8}}})}
    result = asyncio.run(reader.collect(fake, state, NOW, ['badchannel', 'goodchannel']))
    assert len(result['items']) == 1
    assert result['status'] == 'degraded'
    assert result['checkpoint']['channels']['badchannel']['last_id'] == 8
    assert result['checkpoint']['channels']['badchannel']['retry_after'] == NOW.timestamp()+600
    fake.get_entity.reset_mock()
    asyncio.run(reader.collect(fake, {'checkpoint_json': json.dumps(result['checkpoint'])}, NOW, ['badchannel']))
    fake.get_entity.assert_not_called()


def test_private_or_group_entity_never_read():
    fake = client()
    fake.get_entity.return_value = SimpleNamespace(broadcast=False, username='groupname')
    assert asyncio.run(reader.collect(fake, {}, NOW, ['groupname']))['errors']
    fake.get_messages.assert_not_called()


def test_disabled_needs_no_session_or_dependency():
    with patch.dict(os.environ, TELEGRAM_NEWS_READER_ENABLED='false'):
        assert reader.fetch_telegram_news({}, NOW)['items'] == []


def test_stream_ignores_non_allowlisted_chats_and_does_not_advance_cursor():
    msg=message();msg.peer_id=SimpleNamespace(channel_id=123)
    allowed={123:'channel'}
    assert reader.stream_item(msg,allowed,NOW)['url']=='https://t.me/channel/10'
    assert allowed=={123:'channel'}
    msg.peer_id=SimpleNamespace(channel_id=999)
    assert reader.stream_item(msg,allowed,NOW) is None
    msg.peer_id=SimpleNamespace(user_id=123)
    assert reader.stream_item(msg,allowed,NOW) is None


def test_stream_disabled_has_no_client_or_session_access(monkeypatch):
    monkeypatch.setenv('TELEGRAM_NEWS_STREAM_ENABLED','false')
    asyncio.run(reader.telegram_news_stream_loop())


def test_stream_ingests_live_event_catches_up_and_disconnects(monkeypatch, tmp_path):
    from unittest.mock import Mock
    import news_pipeline
    import database
    import scanner_engine
    for key in ('TELEGRAM_NEWS_STREAM_ENABLED','TELEGRAM_NEWS_READER_ENABLED','STOCK_SCANNER_ENABLED'):
        monkeypatch.setenv(key,'true')
    monkeypatch.setenv('TELEGRAM_API_ID','123')
    monkeypatch.setenv('TELEGRAM_API_HASH','test-only')
    monkeypatch.setenv('TELEGRAM_NEWS_SOURCE_CHANNELS','channel')
    session=tmp_path/'test.session';session.touch()
    monkeypatch.setattr(reader,'SESSION',session)
    fake=client()
    fake.connect=AsyncMock();fake.disconnect=AsyncMock()
    fake.is_user_authorized=AsyncMock(return_value=True)
    fake.get_entity.return_value=SimpleNamespace(id=123,broadcast=True,username='channel')
    fake.is_connected=Mock(return_value=True)
    handlers=[]
    fake.add_event_handler=lambda handler,event: handlers.append(handler)
    monkeypatch.setitem(sys.modules,'telethon',SimpleNamespace(
        TelegramClient=Mock(return_value=fake),
        events=SimpleNamespace(NewMessage=lambda:None,MessageEdited=lambda:None)))
    connection=Mock()
    connection.execute.return_value.fetchone.return_value={'checkpoint_json':'{}'}
    monkeypatch.setattr(database,'get_db_connection',lambda:connection)
    ingest=Mock();cycle=Mock();status=Mock()
    monkeypatch.setattr(news_pipeline,'ingest_items',ingest)
    monkeypatch.setattr(news_pipeline,'initialize_providers',Mock())
    monkeypatch.setattr(news_pipeline,'run_feed_cycle',cycle)
    monkeypatch.setattr(scanner_engine,'set_service_status',status)
    async def stop_after_event(seconds):
        msg=message();msg.date=datetime.now(timezone.utc)
        msg.peer_id=SimpleNamespace(channel_id=123)
        await handlers[0](SimpleNamespace(message=msg))
        raise asyncio.CancelledError()
    monkeypatch.setattr(reader.asyncio,'sleep',stop_after_event)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(reader.telegram_news_stream_loop())
    assert len(handlers)==2
    assert ingest.call_args.args[0][0]['url']=='https://t.me/channel/10'
    assert cycle.call_count==1
    assert cycle.call_args.kwargs == {'telegram_stream': True}
    fake.disconnect.assert_awaited_once()
    assert status.call_args.args[1]=='ok'

def test_two_editorial_sources_bootstrap_without_history_then_observe_only_new_posts(monkeypatch):
    from telegram_editorial_trial import CHANNELS, collect_trial_sources

    monkeypatch.setenv('AI_TRADER_OPERATION_MODE', 'news_only')
    observations = {}
    async def entity(name):
        return SimpleNamespace(id=CHANNELS[name], username=name, broadcast=True)

    fake = SimpleNamespace(get_entity=AsyncMock(side_effect=entity),
                            get_messages=AsyncMock(return_value=[message(11)]))
    monkeypatch.setattr('telegram_editorial_trial._read_state',
                        lambda channel: observations.get(channel, ({}, []))[0])

    def save(channel, state, posts, current):
        observations[channel] = state, posts

    monkeypatch.setattr('telegram_editorial_trial._save_observation', save)
    asyncio.run(collect_trial_sources(fake, NOW))
    assert set(observations) == set(CHANNELS)
    assert all(state['last_id'] == 11 and not posts for state, posts in observations.values())
    fake.get_messages.return_value = [message(11), message(12, text='Nvidia wins $200 million contract')]
    asyncio.run(collect_trial_sources(fake, NOW + timedelta(minutes=1)))
    assert all(state['last_id'] == 12 and len(posts) == 1 for state, posts in observations.values())
    fake.get_messages.reset_mock()
    asyncio.run(collect_trial_sources(fake, NOW + timedelta(days=7)))
    assert all(state['status'] == 'complete' for state, posts in observations.values())
    fake.get_messages.assert_not_called()


def test_editorial_trial_does_not_share_the_ordinary_allowlist(monkeypatch):
    monkeypatch.setenv('AI_TRADER_OPERATION_MODE', 'news_only')
    monkeypatch.setenv('TELEGRAM_NEWS_SOURCE_CHANNELS',
                       'financialjuice,walterbloomberg,watcherguru,livesquaw,nikkeiasia,techcrunchcom')
    monkeypatch.delenv('TELEGRAM_TRUMP_CHANNEL_ENABLED', raising=False)
    from telegram_editorial_trial import CHANNELS

    assert not set(CHANNELS) & set(reader.channel_names())


def test_trial_filters_uncertain_market_and_unrelated_startups():
    from telegram_editorial_trial import _classify

    watchlist = [{'ticker': 'NVDA', 'company': 'NVIDIA Corporation'}]
    assert _classify('nikkeiasia', 'ECB cuts interest rates by 25 basis points', '', watchlist)[0] == 'market'
    assert _classify('techcrunchcom', 'ECB cuts interest rates by 25 basis points', '', watchlist)[0] is None
    assert _classify('techcrunchcom', 'Nvidia wins $200 million supply contract', '', watchlist) == ('watchlist', ['NVDA'])
    assert _classify('techcrunchcom', 'Nvidia shares jump as startup raises funds', '', watchlist)[0] is None

def test_trial_recognizes_real_source_formulations():
    from telegram_editorial_trial import _classify

    watched = [{'ticker': 'NVDA', 'company': 'NVIDIA Corporation'}]
    assert _classify('techcrunchcom', 'Nvidia hits pause on chip shipments to Southeast Asia', '',
                     watched) == ('watchlist', ['NVDA'])
    title = 'Australian LNG exporters must reserve some supply to lower domestic prices'
    assert _classify('nikkeiasia', title, 'A new law passed by Parliament sets the requirement.',
                     watched) == ('market', [])
    assert _classify('nikkeiasia', title, 'A new law could be approved.', watched)[0] is None
