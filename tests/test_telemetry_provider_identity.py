"""Regression guards for provider identity at the collector ingress."""
import re
import unittest
from pathlib import Path


CONFIG = Path(__file__).resolve().parents[1] / 'otel' / 'collector.yaml'


class TelemetryProviderIdentityTests(unittest.TestCase):
    def test_provider_filters_require_exact_resource_service_names(self):
        config = CONFIG.read_text()
        for provider, condition, signal in (
            ('claude', 'resource.attributes["service.name"] != "claude-code"', 'log_record'),
            ('claude', 'resource.attributes["service.name"] != "claude-code"', 'metric'),
            ('codex', 'not (resource.attributes["service.name"] == "codex_exec" or '
             'resource.attributes["service.name"] == "codex-app-server" or '
             'resource.attributes["service.name"] == "codex_cli_rs")', 'log_record'),
            ('copilot', 'resource.attributes["service.name"] != "github-copilot"', 'span'),
        ):
            with self.subTest(provider=provider):
                block = re.search(
                    rf'^  filter/{provider}:\n((?:    .*\n)+)', config, re.M
                )
                self.assertIsNotNone(block)
                self.assertIn(
                    f'      {signal}:\n        - \'{condition}\'',
                    block.group(1),
                )
                self.assertIn(
                    f'processors: [filter/{provider}, transform/{provider}, batch]',
                    config,
                )
