"""Idempotent migration command that skips tables/columns that already exist."""

from django.core.management import call_command
from django.core.management.base import BaseCommand
from django.db import connection
from django.db.migrations.recorder import MigrationRecorder


class Command(BaseCommand):
    help = (
        "Safely run migrations by faking already-present tables/columns "
        "before applying any pending schema changes."
    )

    def handle(self, *args, **options):
        with connection.cursor() as cursor:
            existing_tables = set(connection.introspection.table_names(cursor))

            applied = set()
            if "django_migrations" in existing_tables:
                recorder = MigrationRecorder(connection)
                applied = set(recorder.applied_migrations().keys())

            api_core_tables = {
                "api_client_workspace",
                "api_client_environment",
                "api_client_environmentvariable",
                "api_client_collection",
                "api_client_apirequest",
                "api_client_requesthistory",
                "api_client_workspacemember",
            }

            if (
                ("api_client", "0001_initial") not in applied
                and api_core_tables.issubset(existing_tables)
            ):
                self.stdout.write(
                    "Detected existing api_client tables; marking 0001_initial as applied."
                )
                call_command(
                    "migrate",
                    "api_client",
                    "0001_initial",
                    fake=True,
                    interactive=False,
                )

            if (
                ("api_client", "0002_collection_parent") not in applied
                and "api_client_collection" in existing_tables
            ):
                cols = {
                    col.name
                    for col in connection.introspection.get_table_description(
                        cursor, "api_client_collection"
                    )
                }
                if "parent_id" in cols:
                    self.stdout.write(
                        "Detected existing parent_id column; marking 0002_collection_parent as applied."
                    )
                    call_command(
                        "migrate",
                        "api_client",
                        "0002_collection_parent",
                        fake=True,
                        interactive=False,
                    )

            if (
                ("api_client", "0003_apirequest_last_response") not in applied
                and "api_client_apirequest" in existing_tables
            ):
                req_cols = {
                    col.name
                    for col in connection.introspection.get_table_description(
                        cursor, "api_client_apirequest"
                    )
                }
                if "last_response" in req_cols:
                    self.stdout.write(
                        "Detected existing last_response column; marking 0003_apirequest_last_response as applied."
                    )
                    call_command(
                        "migrate",
                        "api_client",
                        "0003_apirequest_last_response",
                        fake=True,
                        interactive=False,
                    )

            if (
                ("api_client", "0004_subscription_models") not in applied
                and {
                    "api_client_usersubscription",
                    "api_client_subscriptionpayment",
                }.issubset(existing_tables)
            ):
                self.stdout.write(
                    "Detected existing subscription tables; marking 0004_subscription_models as applied."
                )
                call_command(
                    "migrate",
                    "api_client",
                    "0004_subscription_models",
                    fake=True,
                    interactive=False,
                )

        call_command("migrate", fake_initial=True, interactive=False)
        self.stdout.write(self.style.SUCCESS("Safe migration completed."))
