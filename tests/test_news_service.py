import os
import sys
import tempfile
import unittest
from datetime import date
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from app import create_app, db
from config import Config
from models import ChildProfile, User
import services.news_service as news_service


class PhilippineNewsServiceTests(unittest.TestCase):
    def setUp(self):
        news_service._NEWS_CACHE.clear()

    def test_curated_articles_are_philippine_based_and_complete(self):
        expected_counts = {
            'nutrition': 18,
            'parenting': 18,
            'safety': 18,
            'fever': 8,
            'cough': 8,
            'colds': 8,
            'diarrhea': 8,
        }
        disallowed_us_terms = (
            'american academy of pediatrics',
            'healthychildren.org',
            'nhtsa',
            'cpsc',
            'seattle children',
            'johns hopkins',
            'winter viral colds',
            'acetaminophen',
        )
        required_keys = {
            'title', 'description', 'source', 'url', 'urlToImage', 'publishedAt', 'category'
        }

        for category, min_count in expected_counts.items():
            articles = news_service.CURATED_FALLBACK_ARTICLES.get(category, [])
            self.assertEqual(len(articles), min_count, f'Unexpected count for {category}')
            for article in articles:
                self.assertEqual(set(article.keys()), required_keys)
                self.assertEqual(article['category'], category)
                self.assertTrue(article['url'].startswith('https://'))
                self.assertTrue(article['urlToImage'].startswith('https://'))
                blob = f"{article['title']} {article['description']} {article['source']}".lower()
                for term in disallowed_us_terms:
                    self.assertNotIn(term, blob, f'Unexpected US term "{term}" in {article["title"]}')

    def test_fetch_offline_returns_six_and_excludes_previous_titles(self):
        with patch.dict(os.environ, {'NEWS_API_KEY': ''}):
            first_batch = news_service.fetch_news_articles('nutrition', limit=6)
            self.assertEqual(len(first_batch), 6)
            first_titles = [a['title'] for a in first_batch]

            second_batch = news_service.fetch_news_articles(
                'nutrition',
                limit=6,
                auto_refresh=True,
                exclude_titles=first_titles,
            )
            self.assertEqual(len(second_batch), 6)
            second_titles = [a['title'] for a in second_batch]
            self.assertEqual(set(first_titles) & set(second_titles), set())

    def test_fetch_all_interleaves_categories(self):
        with patch.dict(os.environ, {'NEWS_API_KEY': ''}):
            articles = news_service.fetch_news_articles('all', limit=6)
            self.assertEqual(len(articles), 6)
            categories = {a['category'] for a in articles}
            self.assertEqual(categories, {'nutrition', 'parenting', 'safety'})

    def test_newsapi_uses_ph_domains_filters_noise_and_pads_to_limit(self):
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {
            'articles': [
                {
                    'title': 'DOH expands free child nutrition and Pinggang Pinoy drive',
                    'description': 'Philippine health centers roll out pediatric nutrition packs.',
                    'source': {'name': 'Philippine Star'},
                    'url': 'https://www.philstar.com/sample-nutrition',
                    'urlToImage': 'https://images.unsplash.com/photo-1498837167922-ddd27525d352?w=800',
                    'publishedAt': '2026-12-01T08:00:00Z',
                },
                {
                    'title': 'Lessons from corporate management awards in Makati',
                    'description': 'Business executives gather for annual summit.',
                    'source': {'name': 'Manila Times'},
                    'url': 'https://www.manilatimes.net/sample-business',
                    'urlToImage': 'https://images.unsplash.com/photo-1498837167922-ddd27525d352?w=800',
                    'publishedAt': '2026-12-02T08:00:00Z',
                },
            ]
        }

        with patch.dict(os.environ, {'NEWS_API_KEY': 'test-key'}):
            with patch('services.news_service.requests.get', return_value=mock_resp) as mock_get:
                articles = news_service.fetch_news_articles('nutrition', limit=6)

        self.assertEqual(len(articles), 6)
        self.assertEqual(articles[0]['title'], 'DOH expands free child nutrition and Pinggang Pinoy drive')
        titles = [a['title'] for a in articles]
        self.assertNotIn('Lessons from corporate management awards in Makati', titles)
        _, kwargs = mock_get.call_args
        self.assertEqual(kwargs['params']['domains'], news_service.PH_NEWS_DOMAINS)
        self.assertIn('Philippines', kwargs['params']['q'])


class RecommendationsEndpointTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fd, cls.db_path = tempfile.mkstemp(suffix='.sqlite')
        os.close(fd)
        cls.original_uri = Config.SQLALCHEMY_DATABASE_URI
        cls.original_options = Config.SQLALCHEMY_ENGINE_OPTIONS
        Config.SQLALCHEMY_DATABASE_URI = f'sqlite:///{cls.db_path}'
        Config.SQLALCHEMY_ENGINE_OPTIONS = {
            key: value for key, value in cls.original_options.items()
            if key != 'connect_args'
        }
        cls.app = create_app()
        cls.app.config['WTF_CSRF_ENABLED'] = False
        with cls.app.app_context():
            db.drop_all()
            db.create_all()
            user = User(email='news-parent@example.com', first_name='Maria', last_name='Santos')
            user.set_password('password123')
            user.children.append(ChildProfile(name='Juan', date_of_birth=date(2023, 5, 10)))
            db.session.add(user)
            db.session.commit()
            cls.child_id = user.children[0].id

    @classmethod
    def tearDownClass(cls):
        with cls.app.app_context():
            db.session.remove()
            db.engine.dispose()
        if os.path.exists(cls.db_path):
            os.remove(cls.db_path)
        Config.SQLALCHEMY_DATABASE_URI = cls.original_uri
        Config.SQLALCHEMY_ENGINE_OPTIONS = cls.original_options

    def setUp(self):
        news_service._NEWS_CACHE.clear()
        self.client = self.app.test_client()
        self.client.post('/auth/login', data={'email': 'news-parent@example.com', 'password': 'password123'})
        with self.client.session_transaction() as sess:
            sess['active_child_id'] = self.child_id

    def test_dashboard_and_recommendations_api_return_philippine_articles(self):
        with patch.dict(os.environ, {'NEWS_API_KEY': ''}):
            dash_resp = self.client.get('/dashboard')
            self.assertEqual(dash_resp.status_code, 200)
            self.assertIn(b'Pinggang Pinoy', dash_resp.data)

            for topic in ('all', 'nutrition', 'parenting', 'safety', 'ailment'):
                api_resp = self.client.get(f'/api/recommendations?topic={topic}')
                self.assertEqual(api_resp.status_code, 200)
                payload = api_resp.get_json()
                self.assertTrue(payload['ok'])
                self.assertEqual(len(payload['articles']), 6)


if __name__ == '__main__':
    unittest.main()
