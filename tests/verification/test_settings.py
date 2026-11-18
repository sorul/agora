from agora.config import Settings


def test_fact_check_model_falls_back_to_default_model() -> None:
  default = Settings(_env_file=None, default_model='fake/debate')
  explicit = Settings(
    _env_file=None, default_model='fake/debate', fact_check_model='fake/fc'
  )

  assert default.fact_check_model is None
  assert default.resolved_fact_check_model == 'fake/debate'
  assert explicit.resolved_fact_check_model == 'fake/fc'
