import uuid
from django.db import migrations, models


def individualizar_pases(apps, schema_editor):
    Usuario = apps.get_model('socios', 'Usuario')
    for usuario in Usuario.objects.using(schema_editor.connection.alias).only('pk').iterator():
        Usuario.objects.using(schema_editor.connection.alias).filter(pk=usuario.pk).update(pase_id=uuid.uuid4())


class Migration(migrations.Migration):
    dependencies = [('socios', '0033_preguntafrecuente_testimonio_cita_duracion_minutos_and_more')]
    operations = [
        migrations.RunPython(individualizar_pases, migrations.RunPython.noop),
        migrations.AlterField(model_name='usuario', name='pase_id', field=models.UUIDField(default=uuid.uuid4, editable=False, unique=True)),
        migrations.AlterField(model_name='usuario', name='rol', field=models.CharField(max_length=20, default='socio', choices=[('socio','Socio'),('admin','Administrador'),('kinesiologo','Kinesiólogo'),('nutricionista','Nutricionista'),('coach','Entrenador'),('recepcionista','Recepcionista')])),
        migrations.AddField(model_name='sesionentrenamiento', name='pausada_desde', field=models.DateTimeField(blank=True, null=True)),
        migrations.AddField(model_name='sesionentrenamiento', name='segundos_pausados', field=models.PositiveIntegerField(default=0)),
    ]
