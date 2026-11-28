# -*- coding: utf-8 -*-
"""
Daily Gold Price Graphic Card Builder (Ultra HD HTML5/Canvas & Pillow Template).
Renders high-resolution 1080x1080 graphic card featuring:
- 3D Metallic Gold Title: "ហាងឆេងមាស"
- Clean Date Badge: "ថ្ងៃ DD/MM/YYYY" (no fixed 07:00 time stamp)
- 3 Crisp White Pill Cards:
  1. 1 តម្លឹង   $X,XXX
  2. 1 ជី       $XXX
  3. 1 អោន     $X,XXX
"""

import base64
import logging
import os
import subprocess
import tempfile
import time
from datetime import datetime
from pathlib import Path
from typing import Optional

from config import BASE_DIR, CAMBODIA_TZ, DAMLUNG_TO_OZ_RATIO

logger = logging.getLogger(__name__)

class DailyGoldPriceCardBuilder:
    def __init__(self):
        self.edge_paths = [
            r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
            r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
            r"C:\Program Files\Google\Chrome\Application\chrome.exe",
            r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe"
        ]
        self._bg_b64 = None
        self._fonts_b64 = {}
        self._load_background()
        self._load_fonts()

    def _load_fonts(self):
        font_map = {
            "koulen": BASE_DIR / "assets" / "Koulen-Regular.ttf",
            "kantumruy": BASE_DIR / "assets" / "KantumruyPro.ttf",
            "outfit_black": BASE_DIR / "assets" / "Outfit-Black.ttf",
            "outfit": BASE_DIR / "assets" / "Outfit.ttf",
        }
        for key, path in font_map.items():
            if path.exists():
                try:
                    with open(path, "rb") as ff:
                        self._fonts_b64[key] = base64.b64encode(ff.read()).decode("utf-8")
                except Exception:
                    pass

    def _load_background(self):
        bg_files = [
            BASE_DIR / "assets" / "gold_card_bg_vip.jpg",
            BASE_DIR / "assets" / "topics" / "gold_bullion_2.jpg",
            BASE_DIR / "assets" / "topics" / "gold_bullion.jpg",
            BASE_DIR / "gold_bars_raw.jpg",
            BASE_DIR / "gold_fx_photoreal_bars.png",
            BASE_DIR / "xauusd_channel_wallpaper.jpg"
        ]
        for f in bg_files:
            if f.exists():
                try:
                    with open(f, "rb") as bf:
                        self._bg_b64 = base64.b64encode(bf.read()).decode("utf-8")
                        logger.info(f"[DailyGoldPriceCardBuilder] Background loaded from {f.name}")
                        break
                except Exception as e:
                    logger.debug(f"Failed to load background image {f}: {e}")

    def _find_browser(self) -> Optional[str]:
        import shutil
        for cmd in ["google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "msedge"]:
            found = shutil.which(cmd)
            if found:
                return found
        for p in self.edge_paths + [
            "/usr/bin/google-chrome",
            "/usr/bin/google-chrome-stable",
            "/usr/bin/chromium",
            "/usr/bin/chromium-browser",
            "/snap/bin/chromium"
        ]:
            if os.path.exists(p):
                return p
        return None

    def build_card_png(self, price_data: dict, session: str = "auto") -> Optional[bytes]:
        """
        Renders an ultra-luxurious 1080x1080 PNG graphic card with dynamic live prices.
        Supports both morning (07:00 ព្រឹក) and evening (07:00 យប់) sessions.
        """
        try:
            # 1. Extract and calculate prices
            oz_price = float(price_data.get("price_oz") or 0.0)
            if oz_price <= 0:
                oz_price = 4152.0

            # Pure Spot conversion for 100% mathematical consistency across all 3 boxes:
            # 1 Troy Ounce = 31.1034768 grams
            # 1 Damlung = 37.5 grams = 1.20565297 Troy Ounces
            # 1 Chi = 3.75 grams = 1/10 of Damlung
            damlung_price = oz_price * DAMLUNG_TO_OZ_RATIO
            chi_price = damlung_price / 10.0

            # Round prices to match clean display
            damlung_str = f"${round(damlung_price):,}"
            chi_str = f"${round(chi_price):,}"
            oz_str = f"${round(oz_price):,}"

            # 2. Extract date (Strictly date only: ថ្ងៃ DD/MM/YYYY, zero fixed 07:00 time)
            now_kh = datetime.now(CAMBODIA_TZ)
            date_str = price_data.get("date_str") or now_kh.strftime("%d/%m/%Y")
            footer_str = f"ថ្ងៃ {date_str}"

            # 3. Build HTML (Fixed pixel coordinates so Chrome & Pillow template match 1:1)
            html_content = self._build_card_html(
                damlung_str=damlung_str,
                chi_str=chi_str,
                oz_str=oz_str,
                date_str=date_str,
                hide_dynamic=False,
            )

            # 4. Render with headless browser if available, or fallback to Pillow
            browser_bin = self._find_browser()
            if not browser_bin:
                logger.info("[DailyGoldPriceCardBuilder] Browser not found — using high-performance Pillow 1080x1080 renderer.")
                return self._render_with_pillow(damlung_str, chi_str, oz_str, footer_str)

            with tempfile.NamedTemporaryFile(suffix=".html", delete=False, mode="w", encoding="utf-8") as tf:
                tf.write(html_content)
                temp_html = tf.name

            temp_png = temp_html.replace(".html", ".png")

            try:
                cmd = [
                    browser_bin,
                    "--headless=new",
                    "--disable-gpu",
                    "--no-sandbox",
                    "--hide-scrollbars",
                    "--window-size=1080,1080",
                    f"--screenshot={temp_png}",
                    temp_html
                ]
                subprocess.run(cmd, timeout=15, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

                if os.path.exists(temp_png) and os.path.getsize(temp_png) > 1000:
                    with open(temp_png, "rb") as pf:
                        png_bytes = pf.read()
                    logger.info(f"[DailyGoldPriceCardBuilder] Rendered card ({len(png_bytes)} bytes) successfully.")
                    return png_bytes
                else:
                    logger.warning("[DailyGoldPriceCardBuilder] Browser render output empty, falling back to Pillow.")
                    return self._render_with_pillow(damlung_str, chi_str, oz_str, footer_str)
            except Exception as render_err:
                logger.warning(f"[DailyGoldPriceCardBuilder] Browser render failed ({render_err}), using Pillow fallback.")
                return self._render_with_pillow(damlung_str, chi_str, oz_str, footer_str)
            finally:
                if os.path.exists(temp_html):
                    try: os.remove(temp_html)
                    except Exception: pass
                if os.path.exists(temp_png):
                    try: os.remove(temp_png)
                    except Exception: pass

        except Exception as e:
            logger.error(f"[DailyGoldPriceCardBuilder] Exception generating card: {e}")
            return self._render_with_pillow(damlung_str, chi_str, oz_str, footer_str)

    def _build_card_html(
        self,
        damlung_str: str,
        chi_str: str,
        oz_str: str,
        date_str: str,
        hide_dynamic: bool = False,
    ) -> str:
        """Builds the brand-new 1080x1080 VIP Gold Card HTML with embedded fonts and exact coordinates."""
        bg_data_url = f"data:image/jpeg;base64,{self._bg_b64}" if self._bg_b64 else ""
        koulen_src = f"data:font/ttf;base64,{self._fonts_b64['koulen']}" if "koulen" in self._fonts_b64 else ""
        kantumruy_src = f"data:font/ttf;base64,{self._fonts_b64['kantumruy']}" if "kantumruy" in self._fonts_b64 else ""
        outfit_src = f"data:font/ttf;base64,{self._fonts_b64.get('outfit_black') or self._fonts_b64.get('outfit', '')}"
        dyn_vis = "hidden" if hide_dynamic else "visible"

        return f"""<!DOCTYPE html>
<html lang="km">
<head>
  <meta charset="UTF-8">
  <title>Daily Gold Price Card</title>
  <style>
    @font-face {{ font-family: 'LocalKoulen'; src: url('{koulen_src}') format('truetype'); font-weight: 400 900; }}
    @font-face {{ font-family: 'LocalKantumruy'; src: url('{kantumruy_src}') format('truetype'); font-weight: 400 900; }}
    @font-face {{ font-family: 'LocalOutfit'; src: url('{outfit_src}') format('truetype'); font-weight: 700 900; }}

    * {{ box-sizing: border-box; margin: 0; padding: 0; }}
    body {{
      width: 1080px;
      height: 1080px;
      overflow: hidden;
      background: #060911;
      font-family: 'LocalKantumruy', 'Kantumruy Pro', sans-serif;
      position: relative;
    }}
    .bg-image {{
      position: absolute;
      inset: 0;
      background: url('{bg_data_url}') center/cover no-repeat;
      filter: brightness(0.92) contrast(1.12) saturate(1.18);
    }}
    .bg-ambient {{
      position: absolute;
      inset: 0;
      background:
        radial-gradient(circle at 50% 25%, rgba(251, 191, 36, 0.14) 0%, transparent 60%),
        linear-gradient(180deg, rgba(4, 7, 14, 0.25) 0%, rgba(4, 7, 14, 0.45) 100%);
    }}
    .main-card {{
      position: absolute;
      left: 85px;
      top: 85px;
      width: 910px;
      height: 910px;
      background: linear-gradient(160deg, rgba(10, 15, 28, 0.62) 0%, rgba(6, 10, 20, 0.76) 100%);
      backdrop-filter: blur(12px) saturate(140%);
      border-radius: 48px;
      border: 2.5px solid rgba(251, 191, 36, 0.72);
      box-shadow:
        0 35px 90px rgba(0, 0, 0, 0.88),
        0 0 65px rgba(245, 158, 11, 0.25),
        inset 0 1.5px 2px rgba(255, 240, 179, 0.40);
    }}
    .inner-frame {{
      position: absolute;
      inset: 14px;
      border-radius: 36px;
      border: 1px solid rgba(251, 191, 36, 0.25);
      pointer-events: none;
    }}
    .tag-pill {{
      position: absolute;
      top: 38px;
      left: 50%;
      transform: translateX(-50%);
      padding: 6px 26px;
      border-radius: 999px;
      background: rgba(251, 191, 36, 0.16);
      border: 1px solid rgba(251, 191, 36, 0.50);
      color: #fcd34d;
      font-family: 'LocalOutfit', sans-serif;
      font-size: 19px;
      font-weight: 800;
      letter-spacing: 3px;
    }}
    .header-title {{
      position: absolute;
      top: 82px;
      left: 0;
      width: 100%;
      text-align: center;
      font-family: 'LocalKoulen', 'Koulen', sans-serif;
      font-size: 106px;
      line-height: 1.08;
      background: linear-gradient(180deg, #ffffff 0%, #fef08a 30%, #fbbf24 62%, #b45309 100%);
      -webkit-background-clip: text;
      -webkit-text-fill-color: transparent;
      filter: drop-shadow(0 6px 18px rgba(0, 0, 0, 0.95)) drop-shadow(0 0 28px rgba(251, 191, 36, 0.48));
    }}
    .date-badge {{
      position: absolute;
      top: 214px;
      left: 225px;
      width: 460px;
      height: 56px;
      border-radius: 999px;
      background: linear-gradient(90deg, rgba(251, 191, 36, 0.14) 0%, rgba(251, 191, 36, 0.24) 50%, rgba(251, 191, 36, 0.14) 100%);
      border: 1.5px solid rgba(251, 191, 36, 0.58);
      box-shadow: 0 6px 18px rgba(0, 0, 0, 0.45), inset 0 1px 1px rgba(255, 255, 255, 0.22);
    }}
    .date-prefix {{
      position: absolute;
      left: 108px;
      top: 0;
      height: 54px;
      line-height: 52px;
      color: #fde68a;
      font-family: 'LocalKantumruy', sans-serif;
      font-size: 31px;
      font-weight: 800;
    }}
    .date-value {{
      position: absolute;
      left: 164px;
      top: 0;
      width: 192px;
      height: 54px;
      line-height: 54px;
      text-align: center;
      color: #fffbeb;
      font-family: 'LocalOutfit', sans-serif;
      font-size: 32px;
      font-weight: 800;
      letter-spacing: 1px;
      visibility: {dyn_vis};
    }}
    .header-divider {{
      position: absolute;
      top: 292px;
      left: 155px;
      width: 600px;
      height: 3px;
      background: linear-gradient(90deg, transparent 0%, #fbbf24 50%, transparent 100%);
      box-shadow: 0 0 14px rgba(251, 191, 36, 0.85);
    }}
    .pill-row {{
      position: absolute;
      left: 60px;
      width: 790px;
      height: 150px;
      border-radius: 34px;
      background: linear-gradient(180deg, #ffffff 0%, #f8fafc 100%);
      border: 2px solid rgba(217, 119, 6, 0.60);
      box-shadow:
        0 20px 40px rgba(0, 0, 0, 0.52),
        inset 0 2px 2px rgba(255, 255, 255, 1);
      overflow: hidden;
    }}
    .pill-row::before {{
      content: '';
      position: absolute;
      left: 0;
      top: 0;
      bottom: 0;
      width: 16px;
      background: linear-gradient(180deg, #fde047 0%, #f59e0b 55%, #b45309 100%);
    }}
    .pill-1 {{ top: 325px; }}
    .pill-2 {{ top: 503px; }}
    .pill-3 {{ top: 681px; }}
    .pill-label {{
      position: absolute;
      left: 54px;
      top: 0;
      height: 146px;
      line-height: 146px;
      font-family: 'LocalKantumruy', sans-serif;
      font-size: 58px;
      font-weight: 900;
      color: #0f172a;
    }}
    .pill-value {{
      position: absolute;
      right: 50px;
      top: 0;
      height: 146px;
      line-height: 146px;
      font-family: 'LocalOutfit', sans-serif;
      font-size: 82px;
      font-weight: 900;
      color: #0b132b;
      letter-spacing: -1.5px;
      visibility: {dyn_vis};
    }}
  </style>
</head>
<body>
  <div class="bg-image"></div>
  <div class="bg-ambient"></div>
  <div class="main-card">
    <div class="inner-frame"></div>
    <div class="tag-pill">XAU/USD • SPOT GOLD</div>
    <div class="header-title">ហាងឆេងមាស</div>
    <div class="date-badge">
      <span class="date-prefix">ថ្ងៃ</span>
      <span class="date-value">{date_str}</span>
    </div>
    <div class="header-divider"></div>

    <div class="pill-row pill-1">
      <span class="pill-label">1 តម្លឹង</span>
      <span class="pill-value">{damlung_str}</span>
    </div>
    <div class="pill-row pill-2">
      <span class="pill-label">1 ជី</span>
      <span class="pill-value">{chi_str}</span>
    </div>
    <div class="pill-row pill-3">
      <span class="pill-label">1 អោន</span>
      <span class="pill-value">{oz_str}</span>
    </div>
  </div>
</body>
</html>
"""

    def _render_with_pillow(self, damlung_str: str, chi_str: str, oz_str: str, footer_str: str) -> Optional[bytes]:
        """Pillow-based Ultra-HD 1080x1080 Graphic Card Renderer for Zero-Dependency Linux Cloud environments."""
        try:
            import io
            from PIL import Image, ImageDraw, ImageFont

            # 1. Prefer Ultra-HD Pre-rendered Base Template (Zero font shaping dependency, 100% flawless Khmer)
            tmpl_path = BASE_DIR / "assets" / "gold_card_base_template.png"
            if tmpl_path.exists():
                img = Image.open(tmpl_path).convert("RGB")
                draw = ImageDraw.Draw(img)

                f_outfit_black = BASE_DIR / "assets" / "Outfit-Black.ttf"
                f_outfit = BASE_DIR / "assets" / "Outfit.ttf"
                f_dejavu = BASE_DIR / "assets" / "DejaVuSans-Bold.ttf"

                font_file_price = f_outfit_black if f_outfit_black.exists() else (f_outfit if f_outfit.exists() else f_dejavu)
                font_file_date = f_outfit_black if f_outfit_black.exists() else (f_outfit if f_outfit.exists() else f_dejavu)

                font_price = ImageFont.truetype(str(font_file_price), 82) if font_file_price.exists() else ImageFont.load_default()
                font_date = ImageFont.truetype(str(font_file_date), 32) if font_file_date.exists() else ImageFont.load_default()

                import re
                d_match = re.search(r'\d{2}/\d{2}/\d{4}', footer_str)
                date_num = d_match.group(0) if d_match else datetime.now(CAMBODIA_TZ).strftime("%d/%m/%Y")

                # Exact coordinates aligned with main-card (85, 85) + date-badge (225, 214) + pill-rows
                # date-value center: x = 85 + 225 + 164 + (192/2) = 570, y = 85 + 214 + 27 = 326
                draw.text((570, 326), date_num, fill=(255, 251, 235), font=font_date, anchor="mm")

                # Prices right-aligned inside the 3 white rounded pills:
                # x = 85 + 60 + 790 - 50 = 885; y = 85 + top + 73
                draw.text((885, 483), damlung_str, fill=(11, 19, 43), font=font_price, anchor="rm")
                draw.text((885, 661), chi_str, fill=(11, 19, 43), font=font_price, anchor="rm")
                draw.text((885, 839), oz_str, fill=(11, 19, 43), font=font_price, anchor="rm")

                out = io.BytesIO()
                img.save(out, format="PNG", quality=95)
                logger.info("[DailyGoldPriceCardBuilder] Rendered card via Ultra-HD template successfully.")
                return out.getvalue()

            bg_path = BASE_DIR / "gold_bars_raw.jpg"
            if bg_path.exists():
                img = Image.open(bg_path).convert("RGBA")
                w, h = img.size
                min_dim = min(w, h)
                left = (w - min_dim) // 2
                top = (h - min_dim) // 2
                img = img.crop((left, top, left + min_dim, top + min_dim))
                img = img.resize((1080, 1080), Image.Resampling.LANCZOS)
            else:
                img = Image.new("RGBA", (1080, 1080), (8, 12, 20, 255))

            # Dark Glassmorphic Card Overlay
            overlay = Image.new("RGBA", (1080, 1080), (0, 0, 0, 0))
            draw_ov = ImageDraw.Draw(overlay)
            draw_ov.rectangle([(0, 0), (1080, 1080)], fill=(8, 12, 20, 185))

            # Glass card in center
            draw_ov.rounded_rectangle([(90, 80), (990, 1000)], radius=36, fill=(15, 23, 42, 220), outline=(212, 175, 55, 140), width=3)
            img = Image.alpha_composite(img, overlay)
            draw = ImageDraw.Draw(img)

            # Khmer & Latin Fonts
            f_koulen = BASE_DIR / "assets" / "Koulen-Regular.ttf"
            f_kantumruy = BASE_DIR / "assets" / "KantumruyPro.ttf"
            f_outfit = BASE_DIR / "assets" / "Outfit.ttf"
            f_dejavu = BASE_DIR / "assets" / "DejaVuSans-Bold.ttf"

            font_title = ImageFont.truetype(str(f_koulen), 92) if f_koulen.exists() else (ImageFont.truetype(str(f_dejavu), 56) if f_dejavu.exists() else ImageFont.load_default())
            font_date = ImageFont.truetype(str(f_kantumruy), 28) if f_kantumruy.exists() else (ImageFont.truetype(str(f_dejavu), 24) if f_dejavu.exists() else ImageFont.load_default())
            font_pill_label = ImageFont.truetype(str(f_kantumruy), 42) if f_kantumruy.exists() else (ImageFont.truetype(str(f_dejavu), 34) if f_dejavu.exists() else ImageFont.load_default())
            font_pill_price = ImageFont.truetype(str(f_outfit), 54) if f_outfit.exists() else (ImageFont.truetype(str(f_kantumruy), 46) if f_kantumruy.exists() else ImageFont.load_default())

            # 3D Gold Title with drop-shadow
            draw.text((540, 154), "ហាងឆេងមាស", fill=(0, 0, 0), font=font_title, anchor="mm")
            draw.text((540, 150), "ហាងឆេងមាស", fill=(255, 215, 0), font=font_title, anchor="mm")

            # Date Badge
            draw.rounded_rectangle([(300, 218), (780, 272)], radius=27, fill=(255, 215, 0, 25), outline=(212, 175, 55, 140), width=2)
            draw.text((540, 244), footer_str, fill=(255, 224, 130), font=font_date, anchor="mm")

            # 3 White Rounded Pill Cards
            pills = [
                ("1 តម្លឹង", damlung_str),
                ("1 ជី", chi_str),
                ("1 អោន", oz_str)
            ]
            start_y = 330
            pill_h = 155
            gap = 50

            for i, (label, val) in enumerate(pills):
                cy = start_y + i * (pill_h + gap)
                cx1, cx2 = 130, 950
                # White Rounded Pill Card
                draw.rounded_rectangle([(cx1, cy), (cx2, cy + pill_h)], radius=32, fill=(255, 255, 255, 255), outline=(212, 175, 55, 190), width=3)
                # Left Gold Accent Pill
                draw.rounded_rectangle([(cx1, cy), (cx1 + 18, cy + pill_h)], radius=16, fill=(212, 175, 55, 255))
                # Label & Price
                draw.text((cx1 + 55, cy + pill_h // 2 - 2), label, fill=(15, 23, 42), font=font_pill_label, anchor="lm")
                draw.text((cx2 - 50, cy + pill_h // 2), val, fill=(15, 23, 42), font=font_pill_price, anchor="rm")

            out = io.BytesIO()
            img.convert("RGB").save(out, format="PNG", quality=95)
            logger.info("[DailyGoldPriceCardBuilder] Rendered 1080x1080 card via Pillow successfully.")
            return out.getvalue()
        except Exception as pe:
            logger.error(f"[DailyGoldPriceCardBuilder] Pillow rendering error: {pe}")
            return None
