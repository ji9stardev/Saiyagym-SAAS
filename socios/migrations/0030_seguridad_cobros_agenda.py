import uuid
from django.db import migrations, models
from django.db.models import Count


def comprobar_horarios(apps, schema_editor):
    Cita = apps.get_model("socios", "Cita")
    duplicadas = (Cita.objects.using(schema_editor.connection.alias)
        .exclude(estado="cancelada").filter(hora__isnull=False)
        .values("profesional_id", "fecha", "hora").annotate(total=Count("id"))
        .filter(total__gt=1))
    if duplicadas.exists():
        raise RuntimeError("Hay citas duplicadas. Resuelve los horarios en la agenda antes de aplicar la migración 0030; no se ha eliminado ninguna cita.")


class Migration(migrations.Migration):
    dependencies = [("socios", "0029_coach_anamnesis")]
    operations = [
        migrations.AddField(model_name="pago", name="clave_cobro", field=models.UUIDField(default=uuid.uuid4, editable=False)),
        migrations.AddField(model_name="pago", name="huella_cobro", field=models.CharField(max_length=64, blank=True, editable=False)),
        migrations.AddField(model_name="compratienda", name="clave_cobro", field=models.UUIDField(default=uuid.uuid4, editable=False)),
        migrations.AddField(model_name="compratienda", name="huella_cobro", field=models.CharField(max_length=64, blank=True, editable=False)),
        migrations.RunPython(comprobar_horarios, migrations.RunPython.noop),
        migrations.AddConstraint(model_name="cita", constraint=models.UniqueConstraint(
            fields=("profesional", "fecha", "hora"),
            condition=~models.Q(estado="cancelada") & models.Q(hora__isnull=False),
            name="cita_horario_no_cancelado_unico")),
    ]
