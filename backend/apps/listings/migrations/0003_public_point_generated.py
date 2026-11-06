# Hand-written (P3-I06, ADR-0005): Home.public_point becomes a column that PostgreSQL computes
# from Home.location (the centre of a 0.0045-degree grid cell). Django can't turn a normal
# column into a generated one in place, so the old column is dropped and added again.
# Safe: nothing ever wrote the old column (it was empty in every database; the dev DB `tolet`
# had 0 homes on 2026-11-05). Changing the grid later needs the same remove + add.

import django.contrib.gis.db.models.fields
import django.contrib.postgres.indexes
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("listings", "0002_lifecycle"),
    ]

    operations = [
        migrations.RemoveField(
            model_name="home",
            name="public_point",
        ),
        migrations.AddField(
            model_name="home",
            name="public_point",
            field=models.GeneratedField(
                db_persist=True,
                expression=models.Func(
                    models.F("location"),
                    output_field=django.contrib.gis.db.models.fields.PointField(
                        geography=True, srid=4326
                    ),
                    template=(
                        "ST_SnapToGrid((%(expressions)s)::geometry, 0.00225, 0.00225, 0.0045, "
                        "0.0045)::geography"
                    ),
                ),
                help_text=(
                    "Approximate point shown publicly: the centre of the ~500 m grid cell that "
                    "holds the map pin. Computed by the database (ADR-0005)."
                ),
                output_field=django.contrib.gis.db.models.fields.PointField(
                    geography=True, srid=4326
                ),
            ),
        ),
        migrations.AddIndex(
            model_name="home",
            index=django.contrib.postgres.indexes.GistIndex(
                fields=["public_point"], name="home_public_point_gist"
            ),
        ),
    ]
