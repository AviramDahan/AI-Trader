from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from news_bid_headlines import bid, same_raise


class BidTests(unittest.TestCase):
    def test_distinct_events(self):
        def parse(title, batch='same'):
            return bid(dict(title=title, published_at='2026-12-21T08:56:00Z', fetched_at=batch))

        joint = parse('Atlas and Birch raise fourth Cedar Group bid to $30 a share')
        single = 'Atlas raises fourth Cedar Group takeover bid to $30 a share'
        self.assertTrue(same_raise(joint, parse(single)))
        for title in (single.replace('fourth', 'fifth'), single.replace('fourth ', ''),
                      single.replace('$30', '£30'), single.replace('$30', '$31'),
                      single.replace('raises', 'withdraws'), single.replace('raises', 'may raise'),
                      single.replace('Atlas', 'Stone'), single.replace('Cedar', 'Cove'),
                      single + ' after rejection', 'Cedar Group accepts fourth Atlas offer',
                      'Atlas completes Cedar Group takeover'):
            with self.subTest(title=title):
                self.assertFalse(same_raise(joint, parse(title)))
        self.assertFalse(same_raise(joint, parse(single, 'later')))
