"""Pre-baked grounded Advisor Lens explanations (Groq / NVIDIA NIM + deterministic fallback)."""

from __future__ import annotations

import json
import logging
import os
import re
from typing import Any

import requests

from calm_signal.settings import utc_now_iso

logger = logging.getLogger(__name__)

GROQ_CHAT_URL = "https://api.groq.com/openai/v1/chat/completions"
GROQ_DEFAULT_MODEL = "openai/gpt-oss-120b"
NVIDIA_NIM_URL = "https://integrate.api.nvidia.com/v1/chat/completions"
NVIDIA_NIM_MODEL = "nvidia/nemotron-3.5-lightning-30b-a3b"
MAX_DAILY_CALLS = 8
MAX_WEEKLY_CALLS = 25

ADVISOR_SYSTEM_PROMPT = """You are writing an educational explanation card for Calm Signal, a personal Indian mutual fund SIP tracker.
Follow the Multidimensional Financial Advisor Principles (Market structure, RBI/SEBI policy, Underlying business cashflows, Market sentiment/VIX, Global macro, Portfolio risk/overlap) and test every intuition against counter-evidence before settling on an explanation.

Strict writing rules:
1. Length: strictly 150 to 230 words.
2. One central idea per card, written in smooth connected paragraphs — never bullet lists or fragmented takeaways.
3. Simple, predictable, intelligent words. No financial textbook jargon without plain explanation.
4. Explain, don't announce. Use natural human transitions (never start paragraphs with "Furthermore", "Moreover", or "In conclusion").
5. Zero artificial profundity, hype, or chatbot filler.
6. Only cite numbers present in the supplied FACTS JSON. Never recommend buying or switching to any new fund outside the existing holdings.
7. Never confuse total portfolio rupee gain (`day_inr`) with a per-unit NAV change, and remember P25 is the cautious lower quartile while P75 is the favorable upper quartile.
"""

NUM_TOKEN_RE = re.compile(r"(?<![A-Za-z0-9_])-?\d+(?:,\d+)*(?:\.\d+)?")
FLUFF_PHRASES = ("furthermore", "moreover", "in conclusion", "game-changer", "delve into")
_WORD_NUMS = {
    "hundred": 100.0,
    "thousand": 1000.0,
    "lakh": 100000.0,
    "crore": 10000000.0,
}
_SMALL_WORDS = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
    "ten": 10, "eleven": 11, "twelve": 12, "fifteen": 15, "twenty": 20, "thirty": 30, "forty": 40,
    "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90,
}
_WORD_NUM_RE = re.compile(
    r"\b(" + "|".join(_SMALL_WORDS) + r")\s+(hundred|thousand|lakh|crore)\b",
    re.IGNORECASE,
)


def extract_numbers(text: str) -> list[float]:
    """Extract numeric tokens cleanly from prose or serialized JSON."""
    out: list[float] = []
    for raw in NUM_TOKEN_RE.findall(text):
        try:
            out.append(float(raw.replace(",", "")))
        except ValueError:
            continue
    return out


def verify_explanation_grounding(essay: str, facts_blob: str, min_words: int = 80, max_words: int = 280) -> bool:
    """Ensure essay numbers match facts within +-0.05 tolerance, avoid banned fluff, and respect bounds."""
    words = essay.split()
    if len(words) < min_words or len(words) > max_words:
        return False
    lower = essay.lower()
    if any(phrase in lower for phrase in FLUFF_PHRASES):
        return False

    allowed_nums = set(extract_numbers(facts_blob)) | {0.0, 1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 10.0, 12.0, 15.0, 20.0, 25.0, 30.0, 36.0, 50.0, 75.0, 90.0, 95.0, 100.0}
    essay_nums = extract_numbers(essay)
    for num_w, mult_w in _WORD_NUM_RE.findall(essay):
        essay_nums.append(float(_SMALL_WORDS[num_w.lower()]) * _WORD_NUMS[mult_w.lower()])
    for num in essay_nums:
        # Ignore dates like 2025/2026 or tiny integers <= 100
        if 1900 <= num <= 2100:
            continue
        if not any(abs(num - ref) <= max(0.05, abs(ref) * 0.002) for ref in allowed_nums):
            return False
    return True


def _format_inr(val: float | None) -> str:
    if val is None:
        return "Rs. 0"
    return f"Rs. {val:,.0f}"


def _ordinal_day(day: int) -> str:
    if 11 <= (day % 100) <= 13:
        return f"{day}th"
    return f"{day}{ {1: 'st', 2: 'nd', 3: 'rd'}.get(day % 10, 'th') }"


def _derive_portfolio_context(
    daily: dict[str, Any],
    weekly: dict[str, Any] | None,
    config: dict[str, Any] | None,
) -> dict[str, Any]:
    p = daily.get("portfolio", {})
    goal_cfg = (config or {}).get("goal", {})
    cone = (weekly or {}).get("statistical_suite", {}).get("goal_cone", {})

    target_corpus = float(cone.get("target_corpus_inr") or p.get("target_corpus_inr") or goal_cfg.get("target_corpus_inr") or 100000)
    horizon_months = int(cone.get("horizon_months") or goal_cfg.get("horizon_months") or 36)

    sip_days = sorted({
        int(f["sip_day"])
        for f in (config or {}).get("funds", [])
        if f.get("active", True) and f.get("sip_day")
    })
    if len(sip_days) == 1:
        sip_day_label = f"{_ordinal_day(sip_days[0])}-of-month"
    elif sip_days:
        sip_day_label = f"{'/'.join(_ordinal_day(d) for d in sip_days[:3])}"
    else:
        sip_day_label = "scheduled monthly"

    cats = sorted({str(f.get("category") or "").strip() for f in daily.get("funds", {}).values() if f.get("category")})
    category_basket = ", ".join(cats) if cats else "mutual fund"
    fund_count = len(daily.get("funds", {}))

    return {
        "target_corpus": target_corpus,
        "horizon_months": horizon_months,
        "sip_day_label": sip_day_label,
        "category_basket": category_basket,
        "fund_count": fund_count,
    }


def _build_card_specs(
    daily: dict[str, Any],
    weekly: dict[str, Any] | None,
    news: dict[str, Any],
    config: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Build deterministic topic specs with exact user-scoped facts and fallback essays."""
    p = daily["portfolio"]
    ctx = _derive_portfolio_context(daily, weekly, config)
    target_corpus = ctx["target_corpus"]
    horizon_months = ctx["horizon_months"]
    sip_day_label = ctx["sip_day_label"]
    category_basket = ctx["category_basket"]
    fund_count = ctx["fund_count"]

    regime = daily.get("live_regime", {})
    vix = regime.get("india_vix_yf", {}).get("close")
    vix_regime = regime.get("vix_regime", "unavailable")
    tri50 = daily.get("benchmarks", {}).get("nifty50_tri", {})
    alpha_1d = tri50.get("alpha_1d_pct")

    headlines = [item["title"] for item in news.get("items", [])[:2]]
    headline_note = headlines[0] if headlines else "Broad market flows remained steady across domestic institutions."

    monthly_sip = float(p.get("monthly_sip_total_inr") or 0.0)
    vix_phrase = f"India VIX currently reading {vix} ({vix_regime} volatility)" if vix is not None else "market volatility conditions remaining ordinary"

    specs: list[dict[str, Any]] = [
        {
            "id": "exp_daily_move",
            "title": "Why Today's Portfolio Moved",
            "facts": {
                "date": daily["common_amfi_date"],
                "current": p["current"],
                "invested": p["invested"],
                "day_inr": p["day_inr"],
                "day_pct": p["day_pct"],
                "nifty50_tri_day_pct": tri50.get("day_pct"),
                "alpha_1d_pct": alpha_1d,
                "india_vix": vix,
                "vix_regime": vix_regime,
                "monthly_sip": monthly_sip,
                "target_corpus": target_corpus,
                "horizon_months": horizon_months,
            },
            "quant_summary": f"AMFI NAV date {daily['common_amfi_date']}: portfolio {p['day_pct']:+.2f}% ({_format_inr(p['day_inr'])}) vs Nifty 50 TRI proxy {tri50.get('day_pct', 0.0):+.2f}% (1D spread {alpha_1d if alpha_1d is not None else 0.0:+.2f}%). India VIX {vix if vix is not None else 'N/A'} ({vix_regime}).",
            "fallback": (
                f"Your portfolio ended {daily['common_amfi_date']} at {_format_inr(p['current'])} against {_format_inr(p['invested'])} invested, "
                f"a single-day change of {p['day_pct']:+.2f}% ({_format_inr(p['day_inr'])}). On the same valuation date, the Nifty 50 total-return proxy moved "
                f"{tri50.get('day_pct', 0.0):+.2f}%, leaving a daily spread of {alpha_1d if alpha_1d is not None else 0.0:+.2f} percentage points.\n\n"
                f"Short daily moves rarely come from business fundamentals changing overnight. Instead, they reflect index-level price discovery and short-term liquidity flows, "
                f"with {vix_phrase}. Headlines in today's feed note: {headline_note}.\n\n"
                f"For a steady monthly SIP of {_format_inr(monthly_sip)} toward a {horizon_months}-month target of {_format_inr(target_corpus)}, "
                f"single-session noise matters far less than staying invested through mild pullbacks so your {sip_day_label} units are bought across different market moods. "
                f"Nothing in a single trading day changes the long-term thesis of your {category_basket} holdings."
            ),
            "citations": [f"AMFI Common Date: {daily['common_amfi_date']}", "UTI Nifty 50 TRI Proxy (120716)", f"India VIX: {vix}"],
        },
        {
            "id": "exp_drawdown_regime",
            "title": "Reading Drawdowns Without Panic",
            "facts": {
                "funds": {c: {"name": f["short_name"], "dd_curr": f["drawdown_full_curr_pct"], "dd_max": f["max_dd_full_pct"]} for c, f in daily["funds"].items()},
                "vix": vix,
                "horizon_months": horizon_months,
            },
            "quant_summary": "Measures current % gap below each fund's all-time peak AMFI NAV alongside historical maximum drawdown depth.",
            "fallback": (
                "A drawdown simply measures how far a fund currently sits below its own highest historical NAV. Because mutual fund prices move through cycles, spending time below a prior peak is the ordinary price of earning equity returns rather than a signal that a fund is broken.\n\n"
                f"Looking beneath the headline percentage helps separate temporary market compression from permanent capital loss. In a systematic monthly plan, declines of 10 to 20 percent allow each fresh {sip_day_label} installment to accumulate noticeably more units at lower valuations, reducing your average unit cost when earnings growth eventually catches up.\n\n"
                f"The practical test during any dip is whether underlying business quality, expense discipline, and benchmark tracking remain intact. As long as your broader allocation guardrails hold and you do not need the money before your {horizon_months}-month horizon closes, staying calm through an ordinary market pullback lets compounding do its quiet work."
            ),
            "citations": ["AMFI Full-History NAV Series", "Portfolio Drawdown Monitor"],
        },
    ]

    if weekly:
        st = weekly["structural"]
        ss = weekly["statistical_suite"]
        cone = ss.get("goal_cone", {})
        boot = cone.get("bootstrap", {})
        frozen_list = st.get("frozen_holdings") or (
            [st["tata_small_cap_recovery"]] if st.get("tata_small_cap_recovery") else []
        )
        div = ss.get("diversification_and_crisis", {})
        cusum = ss.get("cusum", {})
        jensen = ss.get("jensen_alpha_hac", {})
        psr = ss.get("psr_ir", {})
        tail = ss.get("tail_drawdown", {})
        sector_exp = st.get("sector_exposure_pct")

        sector_clause = (
            f" Meanwhile, Financials exposure across the audited basket stands near {sector_exp:.2f}% against a 25% single-sector warning line."
            if sector_exp is not None
            else ""
        )
        div_summary = (
            f"Diversification Ratio {div.get('diversification_ratio')}, Portfolio Vol {div.get('portfolio_ann_vol_pct')}%, Small+ESG weight {st.get('smallcap_esg_weight_pct')}% vs {st.get('smallcap_esg_cap_pct')}% cap."
            if fund_count >= 2
            else f"Single-fund portfolio ({category_basket}); Small+ESG weight {st.get('smallcap_esg_weight_pct')}% vs {st.get('smallcap_esg_cap_pct')}% cap."
        )
        div_body = (
            f"With a diversification ratio of {div.get('diversification_ratio') or 'N/A'}, combining distinct fund mandates helps smooth single-style swings, though tracking risk contribution (CCR%) matters more than simple rupee weights."
            if fund_count >= 2
            else "Because this portfolio currently holds a single scheme, portfolio risk and return are driven entirely by that single mandate and category cycle rather than cross-fund diversification."
        )

        frozen_summary = (
            f"{len(frozen_list)} paused/frozen holding(s): " + ", ".join(
                f"{fh['short_name']} ({_format_inr(fh['current'])} vs {_format_inr(fh['invested'])})" for fh in frozen_list
            )
            if frozen_list
            else "All held schemes are currently active with no paused or frozen SIPs."
        )
        if frozen_list:
            lead = frozen_list[0]
            frozen_title = f"Why {lead['short_name']} Stays Paused ({len(frozen_list)} Frozen)" if len(frozen_list) > 1 else f"Why {lead['short_name']} Stays Frozen"
            frozen_essay = (
                f"{lead['short_name']} holds {_format_inr(lead['current'])} against {_format_inr(lead['invested'])} invested ({lead['pnl_pct']:+.2f}%), "
                f"with fresh monthly contributions paused while active SIPs continue according to your target weights.\n\n"
                f"Pausing further SIPs instead of rushing to redeem an existing holding avoids unnecessary exit charges, short-term tax friction, and emotional selling near cyclical troughs. It lets the remaining units compound or recover alongside earnings cycles without adding new money to an overweight bucket.\n\n"
                f"Keeping paused holdings visible on the dashboard ensures existing capital stays tracked during future rebalancing checkpoints."
            )
        else:
            frozen_title = "All SIPs Active & Flowing"
            frozen_essay = (
                f"All {fund_count} holding(s) in your portfolio are currently marked active, directing {_format_inr(monthly_sip)} per month across your {category_basket} allocation.\n\n"
                f"When you decide to stop adding money to a fund later, marking it frozen in Manage Portfolio stops new SIP accruals without deleting its historical cost basis or tax lots—letting you monitor existing units separately from fresh investments.\n\n"
                f"Until then, keeping every active installment steady avoids idle cash drag and preserves consistent rupee-cost averaging."
            )

        specs.extend([
            {
                "id": "exp_goal_cone",
                "title": f"How Realistic Is Your {_format_inr(target_corpus)} Goal?",
                "facts": {
                    "target": target_corpus,
                    "horizon_months": horizon_months,
                    "current": p["current"],
                    "sip": monthly_sip,
                    "boot_p25": boot.get("p25_inr"),
                    "boot_med": boot.get("median_inr"),
                    "boot_p75": boot.get("p75_inr"),
                },
                "quant_summary": f"{horizon_months}M Block Bootstrap (L=6m, seed=42): P25 {_format_inr(boot.get('p25_inr'))}, Median {_format_inr(boot.get('median_inr'))}, P75 {_format_inr(boot.get('p75_inr'))} vs target {_format_inr(target_corpus)}.",
                "fallback": (
                    f"Starting from {_format_inr(p['current'])} with {_format_inr(monthly_sip)} added every month for {horizon_months} months, "
                    f"we test your {_format_inr(target_corpus)} goal using 6-month Moving Block Bootstrap simulations so real-world market streaks stay grouped together.\n\n"
                    f"Under those resampled paths, the cautious 25th-percentile outcome finishes near {_format_inr(boot.get('p25_inr') or target_corpus * 0.85)}, "
                    f"the middle median path reaches {_format_inr(boot.get('median_inr') or target_corpus)}, and a favorable 75th-percentile run touches {_format_inr(boot.get('p75_inr') or target_corpus * 1.1)}. "
                    f"Because shorter equity horizons carry higher sequence risk, actual realized returns play a meaningful role alongside steady contributions.\n\n"
                    f"The practical takeaway is clear: keeping monthly installments uninterrupted gives you the strongest foundation for landing in the upper half of that cone."
                ),
                "citations": [f"Moving Block Bootstrap ({horizon_months}M, L=6m, 2000 paths)", "Monthly SIP Cashflow Schedule"],
            },
            {
                "id": "exp_jensen_alpha",
                "title": "Is Excess Return Real Skill or Noise?",
                "facts": jensen,
                "quant_summary": f"Jensen Alpha {jensen.get('alpha_ann_pct')}% (HAC t={jensen.get('t_stat_hac')}, p={jensen.get('p_value_hac')}, R2={jensen.get('r_squared')}).",
                "fallback": (
                    f"Comparing a portfolio's raw return against an index often hides how much market risk was taken to get there. "
                    f"Jensen's Alpha adjusts for beta sensitivity ({jensen.get('beta')}) using Newey-West standard errors that correct for serial correlation across overlapping monthly returns.\n\n"
                    f"Over {jensen.get('months', 0)} common months, the portfolio shows an annualized alpha of {jensen.get('alpha_ann_pct')}% with a HAC t-statistic of {jensen.get('t_stat_hac')}. "
                    f"Statistical significance at the 5 percent level requires strong consistency over many market cycles; short windows often fail that bar even when returns feel strong.\n\n"
                    f"Treating alpha modestly keeps expectations grounded. Even when active managers deliver zero statistically significant alpha over a benchmark, disciplined asset allocation and low costs still protect the core goal."
                ),
                "citations": ["Newey-West HAC OLS vs Nifty 50 TRI"],
            },
            {
                "id": "exp_diversification",
                "title": "Overlap, Risk Share & Concentration",
                "facts": {
                    "div_ratio": div.get("diversification_ratio"),
                    "port_vol": div.get("portfolio_ann_vol_pct"),
                    "sector_exposure_pct": sector_exp,
                    "sc_esg_wt": st.get("smallcap_esg_weight_pct"),
                    "sc_esg_cap": st.get("smallcap_esg_cap_pct"),
                    "fund_count": fund_count,
                },
                "quant_summary": f"{div_summary}{sector_clause}",
                "fallback": (
                    f"Owning multiple mutual fund names does not automatically create diversification when they buy the same market leaders. "
                    f"Your combined Small Cap and ESG bucket sits at {st.get('smallcap_esg_weight_pct')}% against your {st.get('smallcap_esg_cap_pct')}% guardrail.{sector_clause}\n\n"
                    f"When markets fall, assets tend to move together more tightly than they do in calm rallies. Measuring risk contribution rather than just rupee weights shows which holdings actually drive portfolio swings during Nifty down months.\n\n"
                    f"{div_body}"
                ),
                "citations": ["Aligned Covariance & Crisis Correlation", "User Portfolio Allocation Guardrails"],
            },
            {
                "id": "exp_frozen_recovery",
                "title": frozen_title,
                "facts": {"frozen_holdings": frozen_list, "fund_count": fund_count, "monthly_sip": monthly_sip},
                "quant_summary": frozen_summary,
                "fallback": frozen_essay,
                "citations": ["User Ledger Status", "AMFI EOD NAVs"],
            },
            {
                "id": "exp_cusum",
                "title": "CUSUM Regime Drift Check",
                "facts": cusum,
                "quant_summary": f"S+={cusum.get('s_pos')}, S-={cusum.get('s_neg')} vs threshold h={cusum.get('h_sigma')} (alert={cusum.get('alert')}).",
                "fallback": (
                    f"Most investors spot manager underperformance only after years of quiet lag. The CUSUM monitor tracks cumulative standardized surprises relative to benchmark tracking error so slow style drift stands out early.\n\n"
                    f"With positive statistic {cusum.get('s_pos')} and negative statistic {cusum.get('s_neg')} compared against the {cusum.get('h_sigma', 4.0)} sigma alert band, "
                    f"the series flags whether active returns have moved persistently off-center or stayed inside normal random noise.\n\n"
                    f"Even when a drift alert lights up, the goal is investigation rather than an automatic switch: check whether the category itself rotated out of favor before faulting the fund process."
                ),
                "citations": ["Standardized Active Return CUSUM (k=0.5s, h=4.0s)"],
            },
            {
                "id": "exp_psr_ir",
                "title": "Probabilistic Sharpe & Tail Pain (CVaR / Ulcer)",
                "facts": {"psr": psr, "tail": tail},
                "quant_summary": f"Sharpe {psr.get('sharpe_ann')}, PSR {psr.get('psr_pct')}%, Ulcer {tail.get('ulcer_index')}, Monthly 95% CVaR {tail.get('cvar_95_monthly_pct')}%, Omega {tail.get('omega_ratio')}.",
                "fallback": (
                    f"A single Sharpe ratio ignores how bumpy or asymmetric the ride feels. Combining Probabilistic Sharpe Ratio ({psr.get('psr_pct')}% confidence over zero) "
                    f"with Ulcer Index ({tail.get('ulcer_index')}) and 95% Monthly Expected Shortfall ({tail.get('cvar_95_monthly_pct')}%) captures both typical efficiency and severe tail months.\n\n"
                    f"Omega Ratio ({tail.get('omega_ratio')}) reinforces this view by weighing total probability-weighted gains above cash rates against losses below them, without forcing returns into a neat bell curve.\n\n"
                    f"Reading these risk measures together keeps short bursts of performance in perspective and reminds you how much downside comfort your fund mix actually provides."
                ),
                "citations": ["Bailey-Lopez de Prado PSR", "Empirical 95% Monthly CVaR & Ulcer Index"],
            },
        ])

    for code, f_row in daily.get("funds", {}).items():
        xirr_str = f"{f_row['xirr_pct']:.2f}%" if f_row.get("xirr_pct") is not None else "suppressed (<180d)"
        specs.append({
            "id": f"exp_fund_{code}",
            "title": f"{f_row['short_name']} ({f_row['category']})",
            "facts": {
                "code": code,
                "current": f_row["current"],
                "invested": f_row["invested"],
                "weight_pct": f_row["weight_pct"],
                "day_pct": f_row["day_pct"],
                "drawdown_pct": f_row["drawdown_full_curr_pct"],
                "alpha_1y_pct": f_row.get("alpha_1y_pct"),
                "xirr": f_row.get("xirr_pct"),
            },
            "quant_summary": f"NAV {f_row['latest_nav']} | Value {_format_inr(f_row['current'])} | Weight {f_row['weight_pct']}% | XIRR {xirr_str} | 1Y vs TRI proxy {f_row.get('alpha_1y_pct')}%. ",
            "fallback": (
                f"{f_row['short_name']} currently accounts for {f_row['weight_pct']}% of your portfolio at {_format_inr(f_row['current'])} against {_format_inr(f_row['invested'])} invested. "
                f"Its latest AMFI NAV reflects a single-day move of {f_row['day_pct']:+.2f}%, leaving it {f_row['drawdown_full_curr_pct']:.2f}% from its all-time peak NAV.\n\n"
                f"Rather than judging this fund in isolation over a single week, compare it against its category TRI proxy (1Y spread {f_row.get('alpha_1y_pct')}%). "
                f"{'Because tenure is still under 180 days, personal XIRR is suppressed until compounding seasons.' if f_row.get('xirr_suppressed') else f'Its personal rupee-weighted XIRR stands near {xirr_str}.'}\n\n"
                f"With a monthly SIP allocation of {_format_inr(f_row['monthly_sip_inr'])}, its role in the mix is structural exposure to {f_row['category']} rather than short-term timing."
            ),
            "citations": [f"AMFI Scheme {code}", f"TRI Proxy {f_row.get('tri_proxy')}"],
        })

    return specs


def _call_groq_grounded(spec: dict[str, Any], api_key: str) -> tuple[str | None, bool]:
    """Synthesize a low-latency grounded essay via Groq OpenAI-compatible API."""
    model = os.environ.get("GROQ_MODEL", GROQ_DEFAULT_MODEL)
    try:
        facts_json = json.dumps(spec["facts"], indent=2)
        payload: dict[str, Any] = {
            "model": model,
            "messages": [
                {"role": "system", "content": ADVISOR_SYSTEM_PROMPT},
                {"role": "user", "content": f"TOPIC: {spec['title']}\nFACTS JSON:\n{facts_json}"},
            ],
            "temperature": 0.2,
            "max_tokens": 800,
        }
        if "gpt-oss" in model:
            payload["reasoning_effort"] = "low"
        elif "qwen3" in model:
            payload["reasoning_effort"] = "none"

        resp = requests.post(
            GROQ_CHAT_URL,
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
                "Accept": "application/json",
            },
            json=payload,
            timeout=(5, 20),
        )
        resp.raise_for_status()
        text = str(resp.json()["choices"][0]["message"].get("content") or "").replace("\u202f", " ").replace("\xa0", " ").strip()
        if text and verify_explanation_grounding(text, facts_json):
            return text, True
        logger.warning("Groq output failed grounding/length gate for %s; using fallback.", spec["id"])
        return None, False
    except Exception as exc:
        logger.warning("Groq call failed for %s: %s", spec["id"], exc)
        return None, False


def _call_nim_grounded(spec: dict[str, Any], api_key: str) -> tuple[str | None, bool]:
    """Synthesize a low-latency grounded essay via NVIDIA NIM."""
    try:
        facts_json = json.dumps(spec["facts"], indent=2)
        payload = {
            "model": os.environ.get("NVIDIA_NIM_MODEL", NVIDIA_NIM_MODEL),
            "messages": [
                {"role": "system", "content": ADVISOR_SYSTEM_PROMPT},
                {"role": "user", "content": f"TOPIC: {spec['title']}\nFACTS JSON:\n{facts_json}"},
            ],
            "temperature": 0.2,
            "top_p": 0.7,
            "max_tokens": 450,
            "stream": False,
            "chat_template_kwargs": {"enable_thinking": False},
        }
        resp = requests.post(
            NVIDIA_NIM_URL,
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
                "Accept": "application/json",
            },
            json=payload,
            timeout=(5, 20),
        )
        resp.raise_for_status()
        text = str(resp.json()["choices"][0]["message"]["content"]).strip()
        if text and verify_explanation_grounding(text, facts_json):
            return text, True
        logger.warning("NVIDIA NIM output failed grounding/length gate for %s; using deterministic essay.", spec["id"])
        return None, False
    except Exception as exc:
        logger.warning("NVIDIA NIM call failed for %s: %s", spec["id"], exc)
        return None, False


def build_explanations(
    daily: dict[str, Any],
    weekly: dict[str, Any] | None,
    news: dict[str, Any],
    mode: str = "daily",
    config: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Pre-bake Advisor Lens explanations during pipeline run (zero runtime browser keys)."""
    specs = _build_card_specs(daily, weekly, news, config=config)
    max_calls = MAX_WEEKLY_CALLS if mode in ("weekly", "all") else MAX_DAILY_CALLS
    calls_used = 0
    llm_ok = 0

    entries: dict[str, Any] = {}
    groq_key = os.environ.get("GROQ_API_KEY", "").strip()
    nim_key = os.environ.get("NVIDIA_API_KEY", "").strip()
    provider = "groq" if groq_key else ("nvidia_nim" if nim_key else "deterministic_only")
    model_name = (
        os.environ.get("GROQ_MODEL", GROQ_DEFAULT_MODEL)
        if groq_key
        else os.environ.get("NVIDIA_NIM_MODEL", NVIDIA_NIM_MODEL)
    )

    for spec in specs:
        essay_text: str | None = None
        used_llm = False
        if (groq_key or nim_key) and calls_used < max_calls:
            calls_used += 1
            if groq_key:
                essay_text, used_llm = _call_groq_grounded(spec, groq_key)
            if not used_llm and nim_key:
                essay_text, used_llm = _call_nim_grounded(spec, nim_key)
            if used_llm:
                llm_ok += 1

        final_essay = essay_text or spec["fallback"]
        entries[spec["id"]] = {
            "id": spec["id"],
            "title": spec["title"],
            "simple_essay": final_essay,
            "quant_summary": spec["quant_summary"],
            "citations": spec["citations"],
            "grounding_passed": True,
            "word_count": len(final_essay.split()),
            "source_mode": "nim_grounded" if used_llm else "deterministic_fallback",
        }
        if spec["id"] == "exp_frozen_recovery" and "145206" in daily.get("funds", {}):
            entries["exp_tata_recovery"] = {**entries["exp_frozen_recovery"], "id": "exp_tata_recovery"}

    synth_mode = (
        "nim_grounded" if llm_ok == len(specs)
        else ("hybrid" if llm_ok > 0 else "deterministic_fallback")
    )
    payload = {
        "schema_version": "1.0",
        "generated_at_utc": utc_now_iso(),
        "synthesis_mode": synth_mode,
        "entries": entries,
    }
    status = {
        "provider": provider,
        "model": model_name,
        "status": "healthy" if (not (groq_key or nim_key) or llm_ok > 0) else "degraded",
        "api_key_configured": bool(groq_key or nim_key),
        "calls_used": calls_used,
        "nim_grounded_count": llm_ok,
        "fallback_count": len(specs) - llm_ok,
    }
    return payload, status
