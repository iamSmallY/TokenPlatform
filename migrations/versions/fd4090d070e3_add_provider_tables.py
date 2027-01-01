from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "fd4090d070e3"
down_revision: str | Sequence[str] | None = "068a587f887f"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "providers",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_providers")),
        sa.UniqueConstraint("name", name=op.f("uq_providers_name")),
    )
    op.create_table(
        "provider_endpoints",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("provider_id", sa.Uuid(), nullable=False),
        sa.Column("type", sa.String(length=32), nullable=False),
        sa.Column("adapter", sa.String(length=32), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["provider_id"],
            ["providers.id"],
            name=op.f("fk_provider_endpoints_provider_id_providers"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_provider_endpoints")),
        sa.UniqueConstraint("provider_id", "adapter", name=op.f("uq_provider_endpoints_provider_id_adapter")),
        sa.UniqueConstraint("provider_id", "id", name=op.f("uq_provider_endpoints_provider_id_id")),
    )
    op.create_table(
        "provider_endpoints_http",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("base_url", sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(
            ["id"],
            ["provider_endpoints.id"],
            name=op.f("fk_provider_endpoints_http_id_provider_endpoints"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_provider_endpoints_http")),
    )
    op.create_table(
        "accounts",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("provider_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("api_key", sa.Text(), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("max_concurrency", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("max_concurrency >= 0", name=op.f("ck_accounts_max_concurrency_nonnegative")),
        sa.CheckConstraint("api_key GLOB 'enc:v[0-9]*:?*'", name=op.f("ck_accounts_api_key_encrypted")),
        sa.ForeignKeyConstraint(
            ["provider_id"],
            ["providers.id"],
            name=op.f("fk_accounts_provider_id_providers"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_accounts")),
        sa.UniqueConstraint("provider_id", "name", name=op.f("uq_accounts_provider_id_name")),
    )
    op.create_table(
        "provider_models",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("provider_id", sa.Uuid(), nullable=False),
        sa.Column("model_id", sa.Text(), nullable=False),
        sa.Column("context_window", sa.Integer(), nullable=True),
        sa.Column("max_input_tokens", sa.Integer(), nullable=True),
        sa.Column("max_output_tokens", sa.Integer(), nullable=True),
        sa.Column("thinking_levels", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("context_window > 0", name=op.f("ck_provider_models_context_window_positive")),
        sa.CheckConstraint("max_input_tokens > 0", name=op.f("ck_provider_models_max_input_tokens_positive")),
        sa.CheckConstraint("max_output_tokens > 0", name=op.f("ck_provider_models_max_output_tokens_positive")),
        sa.CheckConstraint(
            "json_valid(thinking_levels) AND json_type(thinking_levels) = 'array'",
            name=op.f("ck_provider_models_thinking_levels_json_array"),
        ),
        sa.ForeignKeyConstraint(
            ["provider_id"],
            ["providers.id"],
            name=op.f("fk_provider_models_provider_id_providers"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_provider_models")),
        sa.UniqueConstraint("provider_id", "model_id", name=op.f("uq_provider_models_provider_id_model_id")),
        sa.UniqueConstraint("provider_id", "id", name=op.f("uq_provider_models_provider_id_id")),
    )
    op.create_table(
        "provider_endpoint_models",
        sa.Column("provider_id", sa.Uuid(), nullable=False),
        sa.Column("endpoint_id", sa.Uuid(), nullable=False),
        sa.Column("model_id", sa.Uuid(), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.ForeignKeyConstraint(
            ["provider_id", "endpoint_id"],
            ["provider_endpoints.provider_id", "provider_endpoints.id"],
            name=op.f("fk_provider_endpoint_models_provider_id_provider_endpoints"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["provider_id", "model_id"],
            ["provider_models.provider_id", "provider_models.id"],
            name=op.f("fk_provider_endpoint_models_provider_id_provider_models"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("endpoint_id", "model_id", name=op.f("pk_provider_endpoint_models")),
    )
    op.create_index(
        op.f("ix_provider_endpoint_models_model_id"),
        "provider_endpoint_models",
        ["model_id"],
        unique=False,
    )
    op.create_table(
        "model_prices",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("provider_model_id", sa.Uuid(), nullable=False),
        sa.Column("type", sa.String(length=32), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["provider_model_id"],
            ["provider_models.id"],
            name=op.f("fk_model_prices_provider_model_id_provider_models"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_model_prices")),
        sa.UniqueConstraint("provider_model_id", name=op.f("uq_model_prices_provider_model_id")),
    )
    op.create_table(
        "model_prices_reference",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("provider_ref", sa.Text(), nullable=False),
        sa.Column("model_ref", sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(
            ["id"],
            ["model_prices.id"],
            name=op.f("fk_model_prices_reference_id_model_prices"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_model_prices_reference")),
    )
    op.create_table(
        "model_prices_custom",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("input_price", sa.Text(), nullable=False),
        sa.Column("output_price", sa.Text(), nullable=False),
        sa.Column("cache_read_price", sa.Text(), nullable=False),
        sa.Column("cache_write_price", sa.Text(), nullable=False),
        sa.CheckConstraint(
            "json_valid(input_price) AND substr(input_price, 1, 1) GLOB '[0-9]'",
            name=op.f("ck_model_prices_custom_input_price_nonnegative"),
        ),
        sa.CheckConstraint(
            "json_valid(output_price) AND substr(output_price, 1, 1) GLOB '[0-9]'",
            name=op.f("ck_model_prices_custom_output_price_nonnegative"),
        ),
        sa.CheckConstraint(
            "json_valid(cache_read_price) AND substr(cache_read_price, 1, 1) GLOB '[0-9]'",
            name=op.f("ck_model_prices_custom_cache_read_price_nonnegative"),
        ),
        sa.CheckConstraint(
            "json_valid(cache_write_price) AND substr(cache_write_price, 1, 1) GLOB '[0-9]'",
            name=op.f("ck_model_prices_custom_cache_write_price_nonnegative"),
        ),
        sa.ForeignKeyConstraint(
            ["id"],
            ["model_prices.id"],
            name=op.f("fk_model_prices_custom_id_model_prices"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_model_prices_custom")),
    )


def downgrade() -> None:
    op.drop_table("model_prices_custom")
    op.drop_table("model_prices_reference")
    op.drop_table("model_prices")
    op.drop_index(op.f("ix_provider_endpoint_models_model_id"), table_name="provider_endpoint_models")
    op.drop_table("provider_endpoint_models")
    op.drop_table("provider_models")
    op.drop_table("accounts")
    op.drop_table("provider_endpoints_http")
    op.drop_table("provider_endpoints")
    op.drop_table("providers")
