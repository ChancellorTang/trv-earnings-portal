"""Fixed tag list used to filter search results (tags were assigned when the knowledge base was built)."""

TAGS: dict[str, str] = {
    "Earnings & results": "Quarterly or annual financial results, earnings, profitability, combined ratio, core income, return on equity, guidance",
    "Dividends & capital": "Dividends, share repurchases/buybacks, capital management, book value, holding-company liquidity",
    "Debt & ratings": "Debt issuance, notes, credit facilities, credit ratings, financial strength ratings",
    "Investments": "Investment portfolio, net investment income, fixed income yields, alternative investments",
    "Reserves": "Loss reserves, prior-year reserve development, asbestos/environmental, long-tail lines",
    "Pricing & underwriting": "Renewal premium change, rate, retention, exposure, new business, underlying margins, loss trends, social inflation",
    "Catastrophe & weather": "Catastrophe losses, storms, wildfire, hurricanes, severe convective storms, reinsurance, climate resilience",
    "Business Insurance": "Business Insurance segment: middle market, select accounts, national accounts, workers compensation, commercial lines",
    "Bond & Specialty": "Bond & Specialty Insurance segment: surety, management liability, D&O, cyber, fidelity",
    "Personal Insurance": "Personal Insurance segment: auto, homeowners, agency auto, personal lines",
    "Technology & AI": "Technology, digital, data, analytics, artificial intelligence, automation, new tools and platforms",
    "Products & distribution": "New or expanded products and coverages, agents and brokers, distribution partners",
    "Leadership & governance": "Executive appointments, board of directors, governance, proxy, annual meeting",
    "Travelers Institute & policy": "Travelers Institute, public policy, webinars, research reports and risk indexes",
    "Community & philanthropy": "Charitable giving, community programs, Travelers Championship, sponsorships, sustainability reports",
    "Awards & recognition": "Awards, rankings and recognition received by Travelers",
    "M&A & international": "Acquisitions, divestitures, international operations (Canada, UK, Europe)",
    "Legal & regulatory": "Litigation, regulation, state insurance markets, regulatory filings",
    "Events & calls": "Announcements scheduling earnings calls, investor days and conferences",
    "Statutory filings": "Statutory financial statements filed for Travelers insurance subsidiaries",
}

TAG_NAMES = list(TAGS)
