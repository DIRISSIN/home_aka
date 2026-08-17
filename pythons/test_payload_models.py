import os
import unittest

from pydantic import ValidationError


os.environ.setdefault("SUPABASE_URL", "http://localhost:54321")
os.environ.setdefault("SUPABASE_PUBLISHABLE_KEY", "test-key")
os.environ.setdefault("OPENAI_API_KEY", "test-key")
os.environ.setdefault("RAPIDAPI_KEY", "test-key")

from main import CreateSeriesRequest, EpisodeGenerationPayload  # noqa: E402


SPONSOR_BLOCK = {
    "enabled": True,
    "placement": "mid-roll",
    "archetype_style": "technical_case_study",
    "script_flexibility": "guided",
    "brand_name": "Supabase",
    "product_name": "Vector Database",
    "campaign_goal": "signups",
    "compliance_disclosure": "This segment is sponsored by Supabase.",
    "must_say": [
        "Open-source Firebase alternative",
        "Vector embeddings ready in 5 minutes",
    ],
    "forbidden_claims": ["Replaces all SQL databases"],
    "offer": {
        "code": "AUDIT20",
        "discount_detail": "20% off Pro Plan",
        "cta_target_url": (
            "[<http://getauditscript.com/supabase|getauditscript.com/supabase>]"
            "(<https://getauditscript.com/supabase|https://getauditscript.com/supabase>)"
        ),
    },
}

OUTRO_AND_CTA = {
    "primary_cta_type": "watch_next_video",
    "loop_type": "missing_foundation",
    "cliffhanger_problem": "Why the current scaling layer fails under load.",
    "secondary_cta": "sponsor_link_reminder",
    "retention_bridge_prompt": (
        "Do NOT say 'In conclusion' or 'Thanks for watching'. "
        "Bridge immediately into the next mechanical problem."
    ),
}


def model_dump(model):
    if hasattr(model, "model_dump"):
        return model.model_dump()
    return model.dict()


class CreateSeriesRequestTests(unittest.TestCase):
    def test_accepts_slim_blueprint_payload(self):
        request = CreateSeriesRequest(
            user_id="user-123",
            series_name="Architecture Weekly",
            user_description="Explain production scaling tradeoffs.",
            duration_minutes=20,
        )

        serialized = model_dump(request)
        self.assertEqual(serialized["user_id"], "user-123")
        self.assertEqual(serialized["duration_minutes"], 20)
        self.assertNotIn("sponsor_block", serialized)
        self.assertNotIn("intro_strategy", serialized)
        self.assertNotIn("outro_and_cta", serialized)

    def test_rejects_episode_json_fields(self):
        with self.assertRaises(ValidationError):
            CreateSeriesRequest(
                user_id="user-123",
                series_name="Architecture Weekly",
                user_description="Explain production scaling tradeoffs.",
                sponsor_block=SPONSOR_BLOCK,  # type: ignore[call-arg]
            )


class EpisodeGenerationPayloadTests(unittest.TestCase):
    def test_accepts_sponsor_and_outro_payloads(self):
        request = EpisodeGenerationPayload(
            sponsor_block=SPONSOR_BLOCK,
            outro_and_cta=OUTRO_AND_CTA,
        )

        serialized = model_dump(request)
        self.assertEqual(serialized["sponsor_block"], SPONSOR_BLOCK)
        self.assertEqual(serialized["outro_and_cta"], OUTRO_AND_CTA)

    def test_rejects_incomplete_sponsor_offer(self):
        invalid_sponsor = {
            **SPONSOR_BLOCK,
            "offer": {
                "discount_detail": "20% off Pro Plan",
                "cta_target_url": "https://getauditscript.com/supabase",
            },
        }

        with self.assertRaises(ValidationError):
            EpisodeGenerationPayload(
                sponsor_block=invalid_sponsor,
                outro_and_cta=OUTRO_AND_CTA,
            )

    def test_accepts_each_conditional_cta_strategy(self):
        shared = {
            "secondary_cta": "sponsor_link_reminder",
            "retention_bridge_prompt": "Bridge into the selected action.",
        }
        strategies = [
            {
                **shared,
                "primary_cta_type": "watch_next_video",
                "loop_type": "next_step",
                "cliffhanger_problem": "The next system bottleneck.",
            },
            {
                **shared,
                "primary_cta_type": "external_link",
                "destination_type": "lead_magnet",
                "value_proposition": "Download the production checklist.",
            },
            {
                **shared,
                "primary_cta_type": "subscribe",
                "injection_anchor": "post_epiphany",
            },
        ]

        for strategy in strategies:
            with self.subTest(strategy=strategy["primary_cta_type"]):
                request = EpisodeGenerationPayload(outro_and_cta=strategy)
                self.assertEqual(model_dump(request)["outro_and_cta"], strategy)

    def test_rejects_fields_from_the_wrong_cta_strategy(self):
        with self.assertRaises(ValidationError):
            EpisodeGenerationPayload(
                outro_and_cta={
                    "primary_cta_type": "external_link",
                    "loop_type": "next_step",
                    "cliffhanger_problem": "This belongs to the watch-next strategy.",
                    "secondary_cta": "none",
                    "retention_bridge_prompt": "Bridge cleanly.",
                },
            )

    def test_episode_fields_default_to_none(self):
        request = EpisodeGenerationPayload()
        self.assertIsNone(request.sponsor_block)
        self.assertIsNone(request.outro_and_cta)
        self.assertIsNone(request.intro_strategy)


if __name__ == "__main__":
    unittest.main()
