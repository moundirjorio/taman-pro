"""Search regressions; no remote database required."""
import asyncio

from mongomock_motor import AsyncMongoMockClient

from app.search import parse_filters, search_listings


def test_numeric_filters_reject_oversized_and_unicode_input():
    for value in ('9' * 5000, '²', '-5', 'nope'):
        filters = parse_filters({'page': value, 'price_max': value})
        assert filters.page == 1
        assert filters.price_max is None


def test_search_matches_words_across_fields_and_body_type():
    async def run():
        db = AsyncMongoMockClient().test
        await db.listings.insert_many([
            {'status': 'active', 'title': 'Excellent état', 'brand': 'Dacia',
             'model': 'Duster', 'body_type': 'SUV', 'created_at': 1},
            {'status': 'active', 'brand': 'Dacia', 'model': 'Duster',
             'body_type': 'Berline', 'created_at': 2},
            {'status': 'sold', 'brand': 'Dacia', 'model': 'Duster',
             'body_type': 'SUV', 'created_at': 3},
        ])
        filters = parse_filters({'q': 'Dacia Duster', 'body_type': 'SUV', 'page': '999'})
        items, total = await search_listings(db, filters)
        assert total == len(items) == 1
        assert filters.page == 1
        assert items[0]['title'] == 'Excellent état'
        assert 'body_type=SUV' in filters.query_string()
        items, total = await search_listings(db, parse_filters({'q': '.*'}))
        assert items == [] and total == 0
    asyncio.run(run())
