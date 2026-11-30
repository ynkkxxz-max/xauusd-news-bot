import io
import json
import time
import unittest
from datetime import datetime
from http.server import ThreadingHTTPServer
from unittest.mock import MagicMock, patch

import config
import render_server
from analyzers.breaking_velocity import BreakingVelocityEngine
from analyzers.gold_filter import GoldNewsFilter
from analyzers.semantic_deduplicator import SemanticEventDeduplicator
from analyzers.vision_verifier import VisionQualityGate
from collectors.breaking_news import BreakingNewsCollector
from collectors.gold_price_card import DailyGoldPriceCardBuilder
from formatters.khmer_formatter import sanitize_khmer_spelling
from main import XAUUSDNewsAssistantBot


class _MockHTTPHandler(render_server.HealthHandler):
    def __init__(self, path: str):
        self.path = path
        self.command = "GET"
        self.headers = {}
        self.rfile = io.BytesIO()
        self.wfile = io.BytesIO()
        self.status_code = None

    def send_response(self, code, message=None):
        self.status_code = code

    def send_header(self, keyword, value):
        pass

    def end_headers(self):
        pass


class RenderThrottlingTests(unittest.TestCase):
    def test_config_defaults_and_velocity_pacing(self):
        self.assertGreaterEqual(config.BREAKING_ALERT_MIN_GAP, 300.0)
        self.assertGreaterEqual(config.BREAKING_ULTRA_MIN_GAP, 180.0)
        self.assertGreater(config.MAX_DAILY_BREAKING_NEWS, 0)
        self.assertGreaterEqual(config.BREAKING_CHECK_INTERVAL, 30.0)
        self.assertGreaterEqual(config.RSS_CACHE_TTL, 45.0)
        self.assertLessEqual(config.RSS_MAX_WORKERS, 10)
        self.assertGreaterEqual(config.PREWARM_INTERVAL, 20.0)

        std = BreakingVelocityEngine.evaluate_velocity({"title": "Gold steady ahead of data", "description": ""})
        ultra = BreakingVelocityEngine.evaluate_velocity({"title": "Missile strike hits shipping lane", "description": ""})
        self.assertGreaterEqual(std["required_gap"], 600.0)
        self.assertGreaterEqual(ultra["required_gap"], 300.0)

    def test_render_server_uses_threading_and_health_routes(self):
        self.assertTrue(issubclass(render_server._ReusableThreadingHTTPServer, ThreadingHTTPServer))
        for path in ("/", "/health", "/healthz"):
            handler = _MockHTTPHandler(path)
            handler.do_GET()
            self.assertEqual(handler.status_code, 200)
            self.assertEqual(handler.wfile.getvalue(), b"OK")

        status_handler = _MockHTTPHandler("/status")
        status_handler.do_GET()
        self.assertEqual(status_handler.status_code, 200)
        payload = json.loads(status_handler.wfile.getvalue().decode("utf-8"))
        self.assertIn("breaking_min_gap_s", payload)
        self.assertIn("max_daily_breaking", payload)
        self.assertIn("rss_max_workers", payload)

    def test_bounded_caches_prevent_ram_growth(self):
        collector = BreakingNewsCollector()
        for i in range(3050):
            collector.clear_item(news_id=f"id_{i}", title=f"title {i}")
        self.assertLessEqual(len(collector._cleared_ids), 3000)
        self.assertLessEqual(len(collector._cleared_titles), 3000)

        VisionQualityGate._VERIFIED_CACHE.clear()
        for i in range(300):
            VisionQualityGate._cache_put(f"hash_{i}", {"is_valid": True})
        self.assertLessEqual(len(VisionQualityGate._VERIFIED_CACHE), VisionQualityGate._MAX_CACHE_SIZE)
        VisionQualityGate._VERIFIED_CACHE.clear()

    def test_check_breaking_news_respects_cooldown_before_rss_fetch(self):
        bot = XAUUSDNewsAssistantBot.__new__(XAUUSDNewsAssistantBot)
        bot._is_standby_mode = False
        bot._last_cloud_check_ts = time.time()
        bot._last_breaking_sent_ts = time.time() - 30.0
        bot._broadcasted_titles_cache = set()
        bot.news_collector = MagicMock()
        bot._channel_time_since_last_post = MagicMock(return_value=9999.0)

        with patch("main.database.get_state", return_value=str(time.time() - 30.0)):
            bot.check_breaking_news()

        bot.news_collector.fetch_latest_news.assert_not_called()

    def test_check_breaking_news_throttles_daily_cap_crisis_scans(self):
        bot = XAUUSDNewsAssistantBot.__new__(XAUUSDNewsAssistantBot)
        bot._is_standby_mode = False
        bot._last_cloud_check_ts = time.time()
        bot._last_breaking_sent_ts = 0.0
        bot._last_cap_crisis_scan_ts = time.time() - 30.0
        bot._broadcasted_titles_cache = set()
        bot.news_collector = MagicMock()
        bot._channel_time_since_last_post = MagicMock(return_value=9999.0)

        def fake_get_state(key):
            if key == "last_breaking_alert_ts":
                return "0"
            if key.startswith("daily_breaking_count_"):
                return str(config.MAX_DAILY_BREAKING_NEWS)
            return None

        with patch("main.database.get_state", side_effect=fake_get_state):
            bot.check_breaking_news()

        bot.news_collector.fetch_latest_news.assert_not_called()

    def test_check_breaking_news_caps_ai_analyses_per_cycle(self):
        bot = XAUUSDNewsAssistantBot.__new__(XAUUSDNewsAssistantBot)
        bot._is_standby_mode = False
        bot._last_cloud_check_ts = time.time()
        bot._last_breaking_sent_ts = 0.0
        bot._broadcasted_titles_cache = set()
        bot._channel_time_since_last_post = MagicMock(return_value=9999.0)
        bot._get_channel_live_feed_state = MagicMock(return_value=(9999.0, [], [], {}, {}, []))
        bot._is_already_in_telegram_channel = MagicMock(return_value=False)
        bot._news_ts = MagicMock(return_value=time.time() - 60.0)
        bot.news_collector = MagicMock()
        bot.news_collector.fetch_latest_news.return_value = [
            {
                "id": f"n_{i}",
                "title": f"Federal Reserve signals interest rate decision shift #{i}",
                "description": "Detailed macroeconomic coverage exceeding one hundred and twenty characters so enrichment does not trigger external HTTP fetches during unit testing.",
                "source": "Reuters",
                "link": f"https://reuters.com/article-{i}",
            }
            for i in range(6)
        ]
        bot.analyzer = MagicMock()
        bot.analyzer.analyze_breaking_news.return_value = {"is_clear": False}

        with (
            patch("main.database.get_state", return_value="0"),
            patch("main.database.is_news_sent", return_value=False),
            patch("main.database.is_link_already_broadcasted", return_value=False),
            patch("main.database.is_title_already_broadcasted", return_value=False),
            patch("main.database.get_recent_news_titles", return_value=[]),
            patch("main.database.get_recent_khmer_headlines", return_value=[]),
            patch("main.database.record_news_sent"),
            patch("main.GoldNewsFilter.is_gold_relevant", return_value=True),
            patch("main.GoldNewsFilter.is_high_importance", return_value=True),
            patch("main.GoldNewsFilter.get_news_clusters", return_value=[]),
            patch("main.GoldNewsFilter.get_news_entities", return_value=[]),
            patch("main.GoldNewsFilter.is_duplicate_or_similar", return_value=False),
        ):
            bot.check_breaking_news()

        self.assertEqual(bot.analyzer.analyze_breaking_news.call_count, config.MAX_BREAKING_ANALYSES_PER_CYCLE)

    def test_high_importance_filter_rejects_minor_noise_keeps_tier1(self):
        minor_titles = [
            "Turkey faces fossil fuel criticism at Cop31 climate summit",
            "Taiwan showcases unmanned naval drone at maritime expo",
            "North Korea faked artillery shell test photos, NK News reports",
            "Asian airlines face hard choices as jet fuel costs rise",
            "Taiwan develops local AI model to assist dementia patients",
            "A Critic of Beijing Falls Short in Taiwan’s Key Mayoral Election",
        ]
        for t in minor_titles:
            self.assertFalse(GoldNewsFilter.is_high_importance(t, ""), f"Should reject minor story: {t}")

        major_titles = [
            "Federal Reserve cuts interest rate by 25 bps as inflation cools",
            "US CPI inflation accelerates to 3.4% YoY, beating forecast",
            "Israel and Iran trade missile strikes near Strait of Hormuz",
            "Saudi-led coalition strikes Houthi targets as the Iran-backed group vows to hit key ports",
            "Harsh winter in Europe could drive energy prices 'even higher', agency boss warns",
            "OPEC+ extends crude oil production cuts into next quarter",
            "Spot gold surges above $3,700 to new record high on safe-haven demand",
        ]
        for t in major_titles:
            self.assertTrue(GoldNewsFilter.is_high_importance(t, ""), f"Should approve Tier-1 story: {t}")

    def test_daily_gold_price_strict_twice_daily_and_invalid_price_guard(self):
        bot = XAUUSDNewsAssistantBot.__new__(XAUUSDNewsAssistantBot)
        bot._is_standby_mode = False
        bot._last_cloud_check_ts = time.time()
        bot._daily_price_locks = set()
        bot.gold_collector = MagicMock()
        bot.gold_card_builder = MagicMock()
        bot.notifier = MagicMock()
        bot.notifier._last_409_ts = 0.0
        bot._is_daily_price_already_in_channel = MagicMock(return_value=False)

        morning_dt = config.CAMBODIA_TZ.localize(datetime(2026, 11, 28, 7, 1, 0))
        with patch("main.datetime") as mock_dt, patch("main.time.sleep"):
            mock_dt.now.return_value = morning_dt
            mock_dt.fromisoformat.side_effect = datetime.fromisoformat
            # 1. Invalid $0 spot price must NOT send or lock out retry
            bot.gold_collector.fetch_price.return_value = {"price_oz": 0.0}
            with patch("main.database.get_state", return_value="0"), patch("main.database.is_daily_price_sent", return_value=False):
                bot.check_daily_gold_price()
            bot.notifier.send_photo.assert_not_called()
            self.assertNotIn("2026-11-28_morning", bot._daily_price_locks)

            # 2. If 2 cards already sent today, must NOT send a 3rd card
            with patch("main.database.get_state", return_value="2"):
                bot.check_daily_gold_price()
            bot.notifier.send_photo.assert_not_called()

    def test_khmer_spelling_fixes_applied(self):
        from khmer_formatter import sanitize_khmer_spelling as root_sanitize

        for fn in (sanitize_khmer_spelling, root_sanitize):
            cleaned = fn("សមយុទ្ធយោធាអកាស បើកិច្ចប្រតិបត្តិការ")
            self.assertIn("យោធាអាកាស", cleaned)
            self.assertIn("បើកកិច្ច", cleaned)
            iran_clean = fn("អ៊ីរ៉ង់ តេហេរ៉ង់ អ៊ីនធឺណិត អ៊ីស្រាអែល ធ្វើអោយ")
            self.assertEqual(iran_clean, "អ៊ីរ៉ង់ តេហេរ៉ង់ អ៊ីនធឺណិត អ៊ីស្រាអែល ធ្វើឱ្យ")

    def test_semantic_dedup_cache_is_bounded(self):
        SemanticEventDeduplicator._DEDUP_CACHE.clear()
        for i in range(550):
            SemanticEventDeduplicator._cache_put(f"k_{i}", (False, "ok"))
        self.assertLessEqual(len(SemanticEventDeduplicator._DEDUP_CACHE), SemanticEventDeduplicator._MAX_CACHE_SIZE)
        SemanticEventDeduplicator._DEDUP_CACHE.clear()

    def test_new_gold_card_template_renders_without_old_evening_template(self):
        from pathlib import Path
        self.assertFalse((config.BASE_DIR / "assets" / "gold_card_base_template_evening.png").exists())
        self.assertTrue((config.BASE_DIR / "assets" / "gold_card_base_template.png").exists())
        builder = DailyGoldPriceCardBuilder()
        html = builder._build_card_html("$4,405", "$440", "$3,653", "28/11/2026", hide_dynamic=False)
        self.assertNotIn("07:00", html)
        self.assertNotIn("ថ្ងៃ", html)
        self.assertIn("28/11/2026", html)
        png = builder._render_with_pillow("$4,405", "$440", "$3,653", "28/11/2026")
        self.assertIsNotNone(png)
        self.assertGreater(len(png), 100000)

    def test_daily_gold_card_live_channel_detection_and_tie_breaker(self):
        bot = XAUUSDNewsAssistantBot.__new__(XAUUSDNewsAssistantBot)
        bot._is_standby_mode = False
        bot._last_cloud_check_ts = time.time()
        bot._daily_price_locks = set()
        bot.gold_collector = MagicMock()
        bot.gold_card_builder = MagicMock()
        bot.notifier = MagicMock()
        bot.notifier._last_409_ts = 0.0

        sample_html = (
            '<div class="tgme_widget_message_wrap">'
            '<div class="tgme_widget_message" data-post="GoldMarketKH8888/3059">'
            '<a class="tgme_widget_message_photo_wrap" style="width:800px;background-image:url(\'x.jpg\')">'
            '<div class="tgme_widget_message_photo" style="padding-top:100%"></div></a>'
            '<time datetime="2026-11-29T00:00:18+00:00"></time>'
            '</div></div>'
        )
        bot._fetch_channel_html = MagicMock(return_value=sample_html)
        self.assertEqual(bot._get_channel_gold_card_ids("2026-11-29", "morning"), [3059])
        self.assertTrue(bot._is_daily_price_already_in_channel("2026-11-29", "morning"))

        # Tie-breaker: if send_photo returns 3061 while 3059 already exists in channel, self-delete 3061!
        morning_dt = config.CAMBODIA_TZ.localize(datetime(2026, 11, 29, 7, 0, 5))
        bot.gold_collector.fetch_price.return_value = {"price_oz": 3653.49}
        bot.gold_card_builder.build_card_png.return_value = b"P" * 6000
        bot.notifier.send_photo.return_value = {"ok": True, "result": {"message_id": 3061}}
        with (
            patch("main.datetime") as mock_dt,
            patch("main.time.sleep"),
            patch("main.database.get_state", return_value="0"),
            patch("main.database.is_daily_price_sent", return_value=False),
            patch("main.database.record_daily_price_sent"),
            patch("main.database.set_state"),
        ):
            mock_dt.now.return_value = morning_dt
            mock_dt.fromisoformat.side_effect = datetime.fromisoformat
            # Pre-send checks (before & after stagger) see empty channel; post-send check sees [3059, 3061]
            bot._fetch_channel_html = MagicMock(side_effect=["", "", sample_html + '<div class="tgme_widget_message_wrap" data-post="GoldMarketKH8888/3061"></div>'])
            bot.check_daily_gold_price()

        bot.notifier.delete_message.assert_called_once_with(3061)

    def test_render_memory_caches_remain_bounded(self):
        from collectors.story_video_builder import StoryVideoBuilder
        import database

        orig_videos = dict(StoryVideoBuilder._RECENT_USED_VIDEOS)
        orig_dhashes = list(database._MEMORY_DHASH_CACHE)
        try:
            StoryVideoBuilder._RECENT_USED_VIDEOS.clear()
            for idx in range(250):
                StoryVideoBuilder.record_video_used(f"vid_{idx}")
            self.assertLessEqual(len(StoryVideoBuilder._RECENT_USED_VIDEOS), 200)

            database._MEMORY_DHASH_CACHE.clear()
            mock_conn = MagicMock()
            with patch("database.get_db_connection", return_value=mock_conn):
                for idx in range(1050):
                    database.record_image_dhash(f"{idx:016x}")
            self.assertLessEqual(len(database._MEMORY_DHASH_CACHE), 1000)
        finally:
            StoryVideoBuilder._RECENT_USED_VIDEOS.clear()
            StoryVideoBuilder._RECENT_USED_VIDEOS.update(orig_videos)
            database._MEMORY_DHASH_CACHE.clear()
            database._MEMORY_DHASH_CACHE.extend(orig_dhashes)

    def test_website_detached_from_miniapp_and_menu_reset_supported(self):
        with open("index.html", "r", encoding="utf-8") as fh:
            html = fh.read()
        self.assertNotIn("telegram-web-app.js", html)
        self.assertNotIn("CH_B64_KEY", html)
        self.assertNotIn("checkChannelSecurityGate", html)
        self.assertNotIn("xauusd-news-bot-1-a6gh.onrender.com", html)
        self.assertIn('<div id="mainAppContent" style="display: block;">', html)
        self.assertIn("https://t.me/GoldMarketKH8888", html)

        with open("main.py", "r", encoding="utf-8") as fh:
            main_src = fh.read()
        self.assertNotIn('"web_app"', main_src)
        self.assertNotIn("Mini App", main_src)

        from telegram_notifier import TelegramNotifier

        notifier = TelegramNotifier(bot_token="123:abc", chat_id="-100123")
        with patch("telegram_notifier.requests.post") as mock_post:
            mock_post.return_value.json.return_value = {"ok": True}
            self.assertTrue(notifier.reset_chat_menu_button())
            mock_post.assert_called_once_with(
                "https://api.telegram.org/bot123:abc/setChatMenuButton",
                json={"menu_button": {"type": "default"}},
                timeout=10,
            )

    def test_fetch_channel_html_bypasses_cache_when_max_age_zero(self):
        bot = XAUUSDNewsAssistantBot.__new__(XAUUSDNewsAssistantBot)
        bot._cached_channel_html = "stale_cached_html"
        bot._cached_channel_html_ts = time.time()

        # Normal background calls (max_cache_age > 0) keep using the 120s+ cache
        self.assertEqual(bot._fetch_channel_html(max_cache_age=180.0), "stale_cached_html")

        # Anti-duplicate gold card calls (max_cache_age=0.0) MUST bypass the stale cache
        mock_resp = MagicMock()
        mock_resp.read.return_value = b"fresh_live_html"
        mock_resp.info.return_value = {}
        mock_cm = MagicMock()
        mock_cm.__enter__.return_value = mock_resp
        mock_cm.__exit__.return_value = False
        with patch("urllib.request.urlopen", return_value=mock_cm) as mock_open:
            fresh = bot._fetch_channel_html(max_cache_age=0.0)
        self.assertEqual(fresh, "fresh_live_html")
        req_arg = mock_open.call_args[0][0]
        self.assertIn("?_=", req_arg.full_url)

    def test_notifier_preserves_khmer_orthography_and_asset_cache_bounded(self):
        from telegram_notifier import enforce_telegram_char_limit
        from collectors.story_image_builder import StoryImageBuilder
        from analyzers.gemini_analyzer import GeminiAnalyzer

        raw = "🇮🇷 <b>អ៊ីរ៉ង់ និងតេហេរ៉ង់ ធ្វើអោយអ៊ីនធឺណិត និងអ៊ីស្រាអែលប្រឈមភាពតានតឹង</b>"
        cleaned = enforce_telegram_char_limit(raw, 574)
        self.assertIn("អ៊ីរ៉ង់", cleaned)
        self.assertIn("តេហេរ៉ង់", cleaned)
        self.assertIn("ធ្វើឱ្យ", cleaned)
        self.assertIn("អ៊ីនធឺណិត", cleaned)
        self.assertIn("អ៊ីស្រាអែល", cleaned)
        self.assertNotIn("អីរ៉ង់", cleaned)
        self.assertNotIn("តេហេរ៉ង ", cleaned)

        orig_assets = dict(StoryImageBuilder._RECENT_USED_ASSETS)
        try:
            StoryImageBuilder._RECENT_USED_ASSETS.clear()
            with patch("database.set_state"):
                for idx in range(320):
                    StoryImageBuilder.record_asset_used(f"asset_{idx}")
            self.assertLessEqual(len(StoryImageBuilder._RECENT_USED_ASSETS), 300)
        finally:
            StoryImageBuilder._RECENT_USED_ASSETS.clear()
            StoryImageBuilder._RECENT_USED_ASSETS.update(orig_assets)

        az = GeminiAnalyzer(api_key="test-key", model="gemini-3.5-flash-lite")
        mock_payload = {
            "candidates": [{
                "content": {
                    "parts": [{
                        "text": json.dumps({
                            "headline_km": "អ៊ីរ៉ង់ និងអ៊ីស្រាអែល បង្កើនភាពតានតឹងនៅ Strait of Hormuz",
                            "key_event": "ភាពតានតឹងភូមិសាស្ត្រនយោបាយបានកើនឡើងនៅតំបន់មជ្ឈិមបូព៌ា។\n\nស្ថានភាពនេះធ្វើឱ្យវិនិយោគិនបង្កើនការប្រុងប្រយ័ត្នខ្ពស់ក្នុងទីផ្សារសកល។",
                            "impact": "🔶 ហានិភ័យទីផ្សារ៖\nដាក់សម្ពាធលើថ្លៃប្រេងឆៅ និងបង្កើនអតិផរណាសកល"
                        })
                    }]
                }
            }]
        }
        with patch.object(az, "_post", return_value=mock_payload):
            proofed = az.proofread_khmer_post("draft", "draft body text", "impact")
        self.assertIsNotNone(proofed)
        self.assertIn("Strait of Hormuz", proofed["headline_km"])
        self.assertIn("ធ្វើឱ្យ", proofed["key_event"])

    def test_internet_image_fetcher_caps_oversized_downloads(self):
        from collectors.internet_image_fetcher import InternetImageFetcher

        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.headers = {"Content-Type": "image/jpeg", "Content-Length": str(6 * 1024 * 1024)}
        mock_cm = MagicMock()
        mock_cm.__enter__.return_value = mock_resp
        mock_cm.__exit__.return_value = False
        with patch("collectors.internet_image_fetcher.requests.get", return_value=mock_cm):
            data = InternetImageFetcher._download_capped("https://example.com/huge.jpg", max_bytes=5 * 1024 * 1024)
        self.assertEqual(data, b"")

    def test_macro_topic_outranks_unnamed_country_leader(self):
        from collectors.story_image_builder import StoryImageBuilder

        hl = "OPEC+ set to keep oil output unchanged as Iran war, capacity rifts persist"
        recorded = []
        with patch.object(StoryImageBuilder, "is_asset_on_cooldown", return_value=False), \
             patch.object(StoryImageBuilder, "is_image_visually_duplicate", return_value=False), \
             patch.object(StoryImageBuilder, "record_asset_used", side_effect=lambda k: recorded.append(k)):
            img = StoryImageBuilder._build_image_candidate({"title": hl, "description": ""}, "OPEC+ រក្សាផលិតកម្មប្រេង")

        self.assertIsNotNone(img)
        self.assertTrue(recorded and recorded[0].startswith("topic_crude_oil"), f"Expected crude_oil topic, got {recorded}")

    def test_sanitize_khmer_spelling_strips_orphan_dependent_vowels(self):
        from formatters.khmer_formatter import sanitize_khmer_spelling

        raw = "វិធានការនេះបន្តផ្ដល់ឥទ្ធិពលផ្ទាល់ដល់ាតុល្យភាព。。"
        cleaned = sanitize_khmer_spelling(raw)
        self.assertEqual(cleaned, "វិធានការនេះបន្តផ្ដល់ឥទ្ធិពលផ្ទាល់ដល់តុល្យភាព។")

        raw2 = "វាការរំពឹងទុក និងច្របាច់បញ្ចុះតម្លៃ"
        self.assertEqual(sanitize_khmer_spelling(raw2), "ស្ថានភាពនេះឆ្លុះបញ្ចាំងពីការរំពឹងទុក និងទម្លាក់តម្លៃ")

    def test_english_leakage_gate_allows_proper_nouns_rejects_prose_leaks(self):
        from formatters.khmer_formatter import find_unapproved_english_words

        clean_khmer = "🇰🇵 🇨🇳 មេដឹកនាំកូរ៉េខាងជើង លោក Kim Jong Un ជួបជាមួយលោក Xi Jinping និង IRGC ប្រើប្រាស់ Brent"
        self.assertEqual(find_unapproved_english_words(clean_khmer, min_len=3), [])
        self.assertEqual(find_unapproved_english_words(clean_khmer, min_len=4), [])

        leaked_prose = "តម្លៃមាសហក់ឡើង after market crisis with tariffs report"
        leaks = find_unapproved_english_words(leaked_prose, min_len=4)
        self.assertTrue(len(leaks) >= 4, f"Expected English prose leaks, got {leaks}")

    def test_edit_channel_post_smart_falls_back_from_caption_to_text(self):
        import main

        bot = main.XAUUSDNewsAssistantBot.__new__(main.XAUUSDNewsAssistantBot)
        bot._healed_posts_cache = {}
        bot._cached_channel_html = "cached"
        bot.notifier = MagicMock()
        bot.notifier.edit_message_caption.return_value = {"ok": False, "description": "Bad Request: there is no caption in the message"}
        bot.notifier.edit_message_text.return_value = {"ok": True, "result": {"message_id": 3067}}

        with patch("main.database.get_state", return_value=None):
            res = bot._edit_channel_post_smart(3067, "🇺🇸 <b>ចំណងជើងកែថ្មី</b>\n\nអត្ថបទធ្វើឱ្យច្បាស់។")

        self.assertTrue(res.get("ok"))
        bot.notifier.edit_message_caption.assert_called_once()
        bot.notifier.edit_message_text.assert_called_once()
        self.assertEqual(bot._cached_channel_html, "")

    def test_proofread_khmer_post_includes_extra_fix_words_in_prompt(self):
        from analyzers.gemini_analyzer import GeminiAnalyzer

        ga = GeminiAnalyzer(api_key="test-key")
        captured_payload = {}

        def _fake_post(payload):
            captured_payload["p"] = payload
            return {
                "candidates": [{
                    "content": {
                        "parts": [{
                            "text": json.dumps({
                                "headline_km": "🇺🇸 ធនាគារកណ្តាល Fed ពិនិត្យពន្ធនាំចូល",
                                "key_event": "ការសម្រេចចិត្តនេះធ្វើឱ្យទីផ្សារប្រែប្រួលខ្លាំងក្នុងសប្តាហ៍នេះ។\n\nវិនិយោគិនតាមដានអតិផរណាជាបន្តបន្ទាប់។",
                                "impact": "🔶 ហានិភ័យទីផ្សារ៖\nសម្ពាធលើប្រាក់ដុល្លារនិងមាស។",
                            })
                        }]
                    }
                }]
            }

        with patch.object(ga, "_post", side_effect=_fake_post):
            res = ga.proofread_khmer_post(
                "🇺🇸 Fed ពិនិត្យ tariffs",
                "ការសម្រេចចិត្តនេះធ្វើឱ្យ market ប្រែប្រួល។\n\nវិនិយោគិនតាមដាន។",
                "🔶 ហានិភ័យទីផ្សារ៖\nសម្ពាធ។",
                extra_fix_words=["tariffs", "market"],
            )

        self.assertIsNotNone(res)
        sent_prompt = captured_payload["p"]["contents"][0]["parts"][0]["text"]
        self.assertIn("tariffs, market", sent_prompt)

    def test_bootstrap_news_cache_seeds_stale_and_preserves_fresh_items(self):
        import email.utils
        import time
        import main

        now = time.time()
        fresh_pub = email.utils.formatdate(now - 300, usegmt=True)
        stale_pub = email.utils.formatdate(now - 3600, usegmt=True)

        bot = main.XAUUSDNewsAssistantBot.__new__(main.XAUUSDNewsAssistantBot)
        bot._broadcasted_titles_cache = set()
        bot.news_collector = MagicMock()
        bot.news_collector.fetch_latest_news.return_value = [
            {"id": "fresh_1", "title": "Fresh Fed Shock", "link": "https://ex.com/fresh", "source": "Reuters", "pub_date": fresh_pub},
            {"id": "stale_1", "title": "Old Market Wrap", "link": "https://ex.com/stale", "source": "Reuters", "pub_date": stale_pub},
        ]

        with patch("main.database.is_link_already_broadcasted", return_value=False), \
             patch("main.database.is_news_sent", return_value=False), \
             patch("main.database.record_news_sent") as mock_rec:
            bot._bootstrap_news_cache()

        self.assertNotIn("fresh fed shock", bot._broadcasted_titles_cache)
        self.assertIn("old market wrap", bot._broadcasted_titles_cache)
        bot.news_collector.clear_item.assert_called_once_with(news_id="stale_1", link="https://ex.com/stale", title="Old Market Wrap")
        mock_rec.assert_called_once()

    def test_vision_gate_rejects_unverified_tier3_on_429_and_sets_cooldown(self):
        import io
        from PIL import Image
        from analyzers.vision_verifier import VisionQualityGate

        buf = io.BytesIO()
        Image.new("RGB", (600, 400), color=(30, 60, 90)).save(buf, format="JPEG")
        img_bytes = buf.getvalue()

        VisionQualityGate._VERIFIED_CACHE.clear()
        VisionQualityGate._cooldown_until = 0.0
        mock_resp = MagicMock()
        mock_resp.status_code = 429

        with patch("analyzers.vision_verifier.GEMINI_KEYS_POOL", ["dummy_key"]), \
             patch("analyzers.vision_verifier.requests.post", return_value=mock_resp):
            res = VisionQualityGate.verify_image(img_bytes, "USD Index recovery", require_ai_verification=True)

        self.assertFalse(res.get("is_valid"))
        self.assertGreater(VisionQualityGate._cooldown_until, 0.0)
        VisionQualityGate._cooldown_until = 0.0


if __name__ == "__main__":
    unittest.main()
