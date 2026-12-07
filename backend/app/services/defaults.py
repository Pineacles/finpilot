"""Default categories and merchants for a new user (`python -m app.cli create-user`)."""

import logging

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.categorization import Category, Merchant
from app.services import colors
from app.services.merchant_patterns import set_patterns, split_patterns

logger = logging.getLogger(__name__)

# Data hue (0 to 5, see services/colors.py) the design gives to well known categories; every other
# category gets the least used hue when it is created.
DEFAULT_COLOR_INDEX = {
    "Transport": 0,
    "Dining": 1,
    "Groceries": 2,
    "Electronics": 3,
    "Telecom": 4,
    "Shopping": 5,
}

# ── Category hierarchy ──────────────────────────────────────────────
# { "Parent": ["Sub1", "Sub2", ...] }
# Categories without subs are standalone (no children).
CATEGORY_TREE: dict[str, dict] = {
    "Housing": {
        "type": "expense",
        "subs": ["Rent", "Utilities", "Household"],
    },
    "Groceries": {
        "type": "expense",
        "subs": ["Supermarket", "Convenience"],
    },
    "Dining": {
        "type": "expense",
        "subs": ["Restaurants", "Delivery", "Cafe & Snacks"],
    },
    "Transport": {
        "type": "expense",
        "subs": ["Public Transport", "Taxi & Rides"],
    },
    "Car": {
        "type": "expense",
        "subs": ["Fuel", "Charging", "Parking", "Maintenance", "Car Insurance"],
    },
    "Entertainment": {
        "type": "expense",
        "subs": ["Subscriptions", "Gaming", "Going Out", "Lottery & Gambling"],
    },
    "Shopping": {
        "type": "expense",
        "subs": ["Online Shopping", "Clothing", "Electronics"],
    },
    "Health": {
        "type": "expense",
        "subs": ["Insurance", "Medical", "Fitness", "Personal Care"],
    },
    "Education": {
        "type": "expense",
        "subs": ["Tuition", "Learning"],
    },
    "Telecom": {
        "type": "expense",
        "subs": ["Mobile", "Internet"],
    },
    "Finance": {
        "type": "expense",
        "subs": ["Bank Fees", "Investments"],
    },
    "Taxes & Fees": {
        "type": "expense",
        "subs": ["Taxes", "Government Fees"],
    },
    "Travel": {
        "type": "expense",
        "subs": ["Flights", "Accommodation", "Activities"],
    },
    "Gifts & Donations": {
        "type": "expense",
        "subs": [],
    },
    "Income": {
        "type": "income",
        "subs": ["Salary", "Side Income", "Refunds"],
    },
    "Cash": {
        "type": "expense",
        "subs": [],
    },
    "Transfer": {
        "type": "transfer",
        "subs": [],
    },
    "Other": {
        "type": "expense",
        "subs": [],
    },
}

# ── Merchant patterns → subcategory ────────────────────────────────
# merchant_name: (patterns pipe-separated, subcategory_name)
# Transactions are categorized to the MOST SPECIFIC (sub) category.
SWISS_MERCHANTS = {
    # Groceries > Supermarket
    "Migros": ("migros", "Supermarket"),
    "Coop": ("coop-|coop ", "Supermarket"),
    "Denner": ("denner", "Supermarket"),
    "Aldi": ("aldi", "Supermarket"),
    "Lidl": ("lidl", "Supermarket"),
    "Volg": ("volg", "Supermarket"),
    "Spar": ("spar ", "Supermarket"),
    "Landi": ("landi ", "Supermarket"),
    # Groceries > Convenience
    "Kiosk": ("kiosk|avec", "Convenience"),
    # Dining > Restaurants
    "McDonald's": ("mcdonald", "Restaurants"),
    "Burger King": ("burger king", "Restaurants"),
    "Starbucks": ("starbucks", "Cafe & Snacks"),
    # Dining > Delivery
    "JustEat": ("justeat|just eat|eat.ch", "Delivery"),
    "Uber Eats": ("uber eats", "Delivery"),
    # Transport > Public Transport
    "SBB": ("sbb|schweizerische bundesbahnen", "Public Transport"),
    "BLS": ("bls ", "Public Transport"),
    "ZVV": ("zvv", "Public Transport"),
    # Car > Fuel
    "AGROLA": ("agrola", "Fuel"),
    "Migrol": ("migrol", "Fuel"),
    "Shell": ("shell |shell-", "Fuel"),
    "BP": ("bp tankstelle|bp ", "Fuel"),
    # Car > Charging
    "SwissCharge": ("swisscharge", "Charging"),
    # Car > Parking
    "Parkingpay": ("parkingpay", "Parking"),
    # Entertainment > Subscriptions
    "Netflix": ("netflix", "Subscriptions"),
    "Spotify": ("spotify", "Subscriptions"),
    "YouTube": ("youtube|google youtube", "Subscriptions"),
    "Disney+": ("disney", "Subscriptions"),
    "Apple": ("apple.com|apple store", "Subscriptions"),
    "Google One": ("google one", "Subscriptions"),
    # Entertainment > Lottery & Gambling
    "Swisslos": ("swisslos", "Lottery & Gambling"),
    # Entertainment > Gaming
    "Steam": ("steam", "Gaming"),
    # Shopping > Online Shopping
    "Galaxus": ("galaxus|digitec", "Online Shopping"),
    "Zalando": ("zalando", "Clothing"),
    "Amazon": ("amazon|amzn", "Online Shopping"),
    "BRACK.CH": ("brack.ch|brack ", "Online Shopping"),
    "Manor": ("manor", "Online Shopping"),
    # Shopping
    "IKEA": ("ikea", "Household"),
    # Telecom
    "Swisscom": ("swisscom", "Mobile"),
    "Sunrise": ("sunrise", "Mobile"),
    "Salt": ("salt mobile", "Mobile"),
    # Health > Insurance
    "CSS": ("css versicherung|css kranken", "Insurance"),
    "Helsana": ("helsana", "Insurance"),
    "Visana": ("visana", "Insurance"),
    "Concordia": ("concordia", "Insurance"),
    "Mobiliar": ("mobiliar", "Insurance"),
    "AXA": ("axa ", "Insurance"),
    # Finance
    "Viseca": ("viseca payment|viseca card", "Transfer"),
    "Viseca fees": ("viseca fee|viseca interest", "Bank Fees"),
    "PostFinance": ("postfinance", "Transfer"),
    "PayPal": ("paypal", "Online Shopping"),
    "Revolut": ("revolut", "Transfer"),
    # Taxes & Fees
    "Strassenverkehrsamt": ("strassenverkehrsamt", "Government Fees"),
}


async def seed_defaults(db: AsyncSession, user_id: str):
    """Seed the category hierarchy and the merchant database (idempotent). Commits."""
    # 1. Build full category tree
    result = await db.execute(select(Category).where(Category.user_id == user_id))
    existing = {c.name: c for c in result.scalars().all()}

    cat_id_map: dict[str, str] = {}  # name -> id
    used_colors: list[int | None] = [c.color_index for c in existing.values()]

    def pick_color(name: str) -> int:
        index = DEFAULT_COLOR_INDEX.get(name)
        if index is None:
            index = colors.least_used(used_colors)
        used_colors.append(index)
        return index

    for parent_name, info in CATEGORY_TREE.items():
        cat_type = info["type"]
        subs = info["subs"]

        # Create parent if missing
        if parent_name in existing:
            parent = existing[parent_name]
            cat_id_map[parent_name] = parent.id
        else:
            parent = Category(
                user_id=user_id, name=parent_name, type=cat_type, color_index=pick_color(parent_name)
            )
            db.add(parent)
            await db.flush()
            cat_id_map[parent_name] = parent.id
            existing[parent_name] = parent

        # Create subcategories
        for sub_name in subs:
            if sub_name in existing:
                # Ensure parent_id is set (might be old flat category)
                sub = existing[sub_name]
                if sub.parent_id != parent.id:
                    sub.parent_id = parent.id
                cat_id_map[sub_name] = sub.id
            else:
                sub = Category(
                    user_id=user_id,
                    name=sub_name,
                    type=cat_type,
                    parent_id=parent.id,
                    color_index=pick_color(sub_name),
                )
                db.add(sub)
                await db.flush()
                cat_id_map[sub_name] = sub.id
                existing[sub_name] = sub

    # 2. Seed merchants
    result = await db.execute(select(Merchant).where(Merchant.user_id == user_id))
    existing_merchants = {m.name: m for m in result.scalars().all()}

    for name, (patterns, cat_name) in SWISS_MERCHANTS.items():
        cat_id = cat_id_map.get(cat_name)
        if name in existing_merchants:
            # Update existing merchant if category changed
            m = existing_merchants[name]
            if cat_id and m.default_category_id != cat_id:
                m.default_category_id = cat_id
                await set_patterns(db, user_id, m.id, split_patterns(patterns), created_by="system")
        else:
            merchant = Merchant(
                user_id=user_id,
                name=name,
                default_category_id=cat_id,
                is_system=True,
            )
            db.add(merchant)
            await db.flush()
            await set_patterns(db, user_id, merchant.id, split_patterns(patterns), created_by="system")

    await db.commit()
    logger.info(
        f"Seeded {len(cat_id_map)} categories and {len(SWISS_MERCHANTS)} merchants for user {user_id}"
    )


# Older name, still used by the import endpoints and their tests.
seed_merchants = seed_defaults
