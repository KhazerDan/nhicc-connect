"""Regression tests for the latest-service refresh (no network needed)."""
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

SCRIPT = Path(__file__).with_name('latest-service.py')
spec = importlib.util.spec_from_file_location('latest_service', SCRIPT)
service = importlib.util.module_from_spec(spec)
spec.loader.exec_module(service)


def item(video, title, badges, age=None):
    return {'lockupViewModel': {
        'contentId': video,
        'metadata': {'lockupMetadataViewModel': {'title': {'content': title}},
                     'accessibilityLabel': age},
        'contentImage': [{'thumbnailBadgeViewModel': badge} for badge in badges],
    }}


def page(*items, assignment='var ytInitialData'):
    return '<script>' + assignment + ' = ' + json.dumps({'contents': list(items)}) + ';</script>'


OLD = item('AAAAAAAAAAA', 'Older replay', [{'text': '1:39:42'}], 'Streamed 2 weeks ago')
NEW = item('BBBBBBBBBBB', 'Latest replay', [{'text': '1:45:30'}], 'Streamed 2 days ago')
LIVE = item('CCCCCCCCCCC', 'Live service', [{'text': 'LIVE'}])
UPCOMING = item('DDDDDDDDDDD', 'Upcoming service', [{'text': 'UPCOMING'}, {'text': '1:03'}], 'Streamed 1 second ago')
GOOD = page(OLD, NEW, UPCOMING)
BAD = '<html><body>Unexpected YouTube page</body></html>'


class LatestServiceTests(unittest.TestCase):
    def test_completed_order_and_upcoming_exclusion(self):
        manifest = service.service_manifest(GOOD)
        self.assertEqual(manifest['video'], 'BBBBBBBBBBB')
        self.assertEqual([s['video'] for s in manifest['services']], ['BBBBBBBBBBB', 'AAAAAAAAAAA'])
        self.assertEqual(manifest['upcoming']['video'], 'DDDDDDDDDDD')

    def test_live_detection_and_timestamp(self):
        manifest = service.service_manifest(page(OLD, NEW, LIVE))
        self.assertEqual(manifest['video'], 'BBBBBBBBBBB')
        self.assertEqual(manifest['live']['video'], 'CCCCCCCCCCC')
        self.assertGreater(manifest['liveCheckedAt'], 0)

    def test_live_from_channel_listing(self):
        manifest = service.service_manifest(GOOD, page(LIVE))
        self.assertEqual(manifest['live']['video'], 'CCCCCCCCCCC')

    def test_alternative_initial_data_assignments(self):
        for assignment in ('window["ytInitialData"]', "window['ytInitialData']", 'window.ytInitialData', 'ytInitialData'):
            with self.subTest(assignment=assignment):
                self.assertEqual(service.service_manifest(page(NEW, assignment=assignment))['video'], 'BBBBBBBBBBB')

    def test_missing_initial_data(self):
        with self.assertRaisesRegex(service.YouTubeDataError, 'did not contain ytInitialData'):
            service.service_manifest(BAD)

    def test_malformed_json(self):
        with self.assertRaises(service.YouTubeDataError):
            service.service_manifest('<script>var ytInitialData = {oops</script>')

    def test_no_confirmed_completed_service(self):
        with self.assertRaisesRegex(service.YouTubeDataError, 'dated, completed service'):
            service.service_manifest(page(LIVE, UPCOMING))

    def test_invalid_item_does_not_discard_good_items(self):
        self.assertEqual(service.service_manifest(page({'lockupViewModel': {'contentId': 'EEEEEEEEEEE', 'metadata': None}}, NEW))['video'], 'BBBBBBBBBBB')

    def test_retry_until_parsing_succeeds(self):
        with patch.object(service, 'read_page', side_effect=[OSError('network unavailable'), BAD, GOOD]) as reader, patch.object(service.time, 'sleep'):
            manifest = service.read_and_parse(service.PLAYLIST_URL, service.service_manifest)
        self.assertEqual(reader.call_count, 3)
        self.assertEqual(manifest['video'], 'BBBBBBBBBBB')

    def test_playlist_failure_preserves_manifest_byte_for_byte(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / 'latest.json'
            previous = b'{"video":"AAAAAAAAAAA","services":[{"video":"AAAAAAAAAAA","title":"Older replay"}]}\n'
            path.write_bytes(previous)
            with patch.object(service, 'read_page', return_value=BAD) as reader, patch.object(service.time, 'sleep'):
                with self.assertRaises(service.YouTubeDataError):
                    service.refresh(path)
            self.assertEqual(reader.call_count, 3)
            self.assertEqual(path.read_bytes(), previous)

    def test_channel_failure_does_not_prevent_completed_refresh(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / 'latest.json'
            with patch.object(service, 'read_page', side_effect=[GOOD, BAD, BAD, BAD]) as reader, patch.object(service.time, 'sleep'):
                manifest = service.refresh(path)
            self.assertEqual(reader.call_count, 4)
            self.assertEqual(json.loads(path.read_text()), manifest)
            self.assertEqual(manifest['video'], 'BBBBBBBBBBB')
            self.assertIsNone(manifest['live'])

    def test_channel_live_updates_manifest(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / 'latest.json'
            with patch.object(service, 'read_page', side_effect=[GOOD, page(LIVE)]):
                manifest = service.refresh(path)
            self.assertEqual(manifest['live']['video'], 'CCCCCCCCCCC')
            self.assertGreater(manifest['liveCheckedAt'], 0)
            self.assertEqual(json.loads(path.read_text()), manifest)


if __name__ == '__main__':
    unittest.main()
