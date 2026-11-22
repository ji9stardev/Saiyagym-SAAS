from decimal import Decimal
import re

from django import forms
from django.contrib.auth.forms import PasswordResetForm, UserCreationForm
from django.contrib.auth.password_validation import validate_password
from django.forms import inlineformset_factory, modelformset_factory

from .models import (
    Anamnesis,
    ConfiguracionSitio,
    Consejo,
    Ejercicio,
    EvaluacionFisica,
    EvaluacionNutricional,
    FotoGaleria,
    Membresia,
    MiembroEquipo,
    NotaProfesional,
    Pago,
    PagoServicioKine,
    PerfilKinesiologo,
    PlanNutricional,
    Plan,
    Producto,
    Rutina,
    RutinaEjercicio,
    SerieRegistrada,
    SesionKinesiologia,
    ServicioAdicional,
    Usuario,
)


class CodigoSocioCleanMixin:
    """Normalizes a blank codigo_socio to None so the DB's unique constraint
    allows multiple socios with no legacy code (Postgres treats NULL != NULL,
    but would reject more than one empty string)."""

    def clean_codigo_socio(self):
        return self.cleaned_data.get("codigo_socio") or None


from .identidad import RutValidoMixin
from .permisos import socios_del_operador


class SocioForm(RutValidoMixin, CodigoSocioCleanMixin, forms.ModelForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['entrenador'].widget.attrs['class'] = 'form-select'

    class Meta:
        model = Usuario
        fields = ["rut", "codigo_socio", "nombre", "apellido", "email", "telefono", "activo", "entrenador"]
        widgets = {
            "rut": forms.TextInput(attrs={"class": "form-control", "placeholder": "12345678-9"}),
            "codigo_socio": forms.TextInput(attrs={"class": "form-control", "placeholder": "Ej: 0245"}),
            "nombre": forms.TextInput(attrs={"class": "form-control"}),
            "apellido": forms.TextInput(attrs={"class": "form-control"}),
            "email": forms.EmailInput(attrs={"class": "form-control"}),
            "telefono": forms.TextInput(attrs={"class": "form-control"}),
            "activo": forms.CheckboxInput(attrs={"class": "form-check-input"}),
        }


class SocioCreateForm(RutValidoMixin, CodigoSocioCleanMixin, UserCreationForm):
    class Meta:
        model = Usuario
        fields = ["rut", "codigo_socio", "nombre", "apellido", "email", "telefono"]
        widgets = {
            "rut": forms.TextInput(attrs={"class": "form-control", "placeholder": "12345678-9"}),
            "codigo_socio": forms.TextInput(attrs={"class": "form-control", "placeholder": "Ej: 0245"}),
            "nombre": forms.TextInput(attrs={"class": "form-control"}),
            "apellido": forms.TextInput(attrs={"class": "form-control"}),
            "email": forms.EmailInput(attrs={"class": "form-control"}),
            "telefono": forms.TextInput(attrs={"class": "form-control"}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["password1"].widget.attrs.update({"class": "form-control"})
        self.fields["password2"].widget.attrs.update({"class": "form-control"})

    def clean_whatsapp(self):
        return normalizar_whatsapp(self.cleaned_data.get("whatsapp"))


class PersonalCreateForm(RutValidoMixin, UserCreationForm):
    """Crea cuentas de kinesiólogo/nutricionista desde el panel admin."""

    class Meta:
        model = Usuario
        fields = ["rut", "nombre", "apellido", "email", "telefono", "whatsapp", "rol", "puede_registrar_cobros"]
        labels = {"whatsapp": "WhatsApp (opcional)"}
        widgets = {
            "rut": forms.TextInput(attrs={"class": "form-control", "placeholder": "12345678-9"}),
            "nombre": forms.TextInput(attrs={"class": "form-control"}),
            "apellido": forms.TextInput(attrs={"class": "form-control"}),
            "email": forms.EmailInput(attrs={"class": "form-control"}),
            "telefono": forms.TextInput(attrs={"class": "form-control"}),
            "whatsapp": forms.TextInput(attrs={"class": "form-control", "placeholder": "56912345678", "inputmode": "tel"}),
            "rol": forms.Select(attrs={"class": "form-select"}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["rol"].choices = [
            (Usuario.Rol.COACH, "Entrenador (alumnos asignados)"),
            (Usuario.Rol.RECEPCIONISTA, "Recepcionista"),
            (Usuario.Rol.KINESIOLOGO, "Kinesiólogo"),
            (Usuario.Rol.NUTRICIONISTA, "Nutricionista"),
        ]
        self.fields["password1"].widget.attrs.update({"class": "form-control"})
        self.fields["password2"].widget.attrs.update({"class": "form-control"})


def normalizar_whatsapp(valor):
    """Deja solo dígitos; a un celular chileno de 9 dígitos (9XXXXXXXX) le antepone 56."""
    digitos = re.sub(r"\D", "", valor or "")
    if not digitos:
        return ""
    if len(digitos) == 9 and digitos.startswith("9"):
        digitos = "56" + digitos
    if not 10 <= len(digitos) <= 15:
        raise forms.ValidationError("Ingresa el número con código de país, por ejemplo 56912345678.")
    return digitos


class ContactoProfesionalForm(forms.ModelForm):
    """El kinesiólogo/nutricionista edita su WhatsApp público desde su panel."""

    class Meta:
        model = Usuario
        fields = ["whatsapp"]
        labels = {"whatsapp": "WhatsApp"}
        widgets = {
            "whatsapp": forms.TextInput(attrs={"class": "form-control", "placeholder": "56912345678", "inputmode": "tel"}),
        }

    def clean_whatsapp(self):
        return normalizar_whatsapp(self.cleaned_data.get("whatsapp"))


FIRMAS_COMPROBANTE = {
    "jpg": b"\xff\xd8\xff",
    "jpeg": b"\xff\xd8\xff",
    "png": b"\x89PNG\r\n\x1a\n",
    "webp": b"RIFF",
    "pdf": b"%PDF-",
}


def validar_comprobante(comprobante, max_mb=5):
    """Los comprobantes se sirven desde MEDIA en el mismo dominio: solo se aceptan
    imágenes y PDF cuyo contenido coincida con la extensión (nada de HTML/SVG).
    También valida los documentos clínicos, con un tope de tamaño mayor."""
    if not comprobante:
        return comprobante
    if comprobante.size > max_mb * 1024 * 1024:
        raise forms.ValidationError(f"El archivo no puede superar los {max_mb} MB.")
    extension = comprobante.name.rsplit(".", 1)[-1].lower() if "." in comprobante.name else ""
    firma = FIRMAS_COMPROBANTE.get(extension)
    if firma is None:
        raise forms.ValidationError("Formato no permitido. Sube una imagen JPG, PNG o WEBP, o un PDF.")
    cabecera = comprobante.read(12)
    comprobante.seek(0)
    if not cabecera.startswith(firma) or (extension == "webp" and cabecera[8:12] != b"WEBP"):
        raise forms.ValidationError("El archivo no parece ser una imagen o PDF válido.")
    return comprobante


class PerfilKinesiologoForm(forms.ModelForm):
    class Meta:
        model = PerfilKinesiologo
        fields = [
            "tarifa_sesion_individual", "tarifa_pack_5", "tarifa_pack_10",
            "banco", "tipo_cuenta", "numero_cuenta", "titular_nombre", "rut_titular", "alias_o_link_pago",
        ]
        widgets = {
            "tarifa_sesion_individual": forms.NumberInput(attrs={"class": "form-control", "step": "1", "min": "0", "placeholder": "Ej: 15000"}),
            "tarifa_pack_5": forms.NumberInput(attrs={"class": "form-control", "step": "1", "min": "0", "placeholder": "Ej: 65000"}),
            "tarifa_pack_10": forms.NumberInput(attrs={"class": "form-control", "step": "1", "min": "0", "placeholder": "Ej: 120000"}),
            "banco": forms.TextInput(attrs={"class": "form-control"}),
            "tipo_cuenta": forms.TextInput(attrs={"class": "form-control"}),
            "numero_cuenta": forms.TextInput(attrs={"class": "form-control"}),
            "titular_nombre": forms.TextInput(attrs={"class": "form-control"}),
            "rut_titular": forms.TextInput(attrs={"class": "form-control", "placeholder": "12345678-9"}),
            "alias_o_link_pago": forms.TextInput(attrs={"class": "form-control", "placeholder": "Alias de transferencia o link de cobro"}),
        }


class SesionKinesiologiaForm(forms.ModelForm):
    """Registro de una sesión de kinesiología. Las mediciones son pares nombre/valor
    libres (ej. "Flexión rodilla (°)" = 125) para poder graficar su evolución."""

    MEDICIONES = 3
    ESCALA_DOLOR = [(i, str(i)) for i in range(11)]

    dolor_antes = forms.TypedChoiceField(
        choices=ESCALA_DOLOR, coerce=int, required=False, empty_value=None,
        widget=forms.HiddenInput, label="Dolor al llegar",
    )
    dolor_despues = forms.TypedChoiceField(
        choices=ESCALA_DOLOR, coerce=int, required=False, empty_value=None,
        widget=forms.HiddenInput, label="Dolor al terminar",
    )
    tecnicas = forms.MultipleChoiceField(
        choices=[(t, t) for t in SesionKinesiologia.TECNICAS], required=False,
        widget=forms.CheckboxSelectMultiple, label="Técnicas aplicadas",
    )

    class Meta:
        model = SesionKinesiologia
        fields = ["asistio", "dolor_antes", "dolor_despues", "subjetivo", "objetivo", "plan", "tecnicas", "ejercicios_casa", "proxima_cita", "proxima_cita_hora"]
        widgets = {
            "asistio": forms.CheckboxInput(attrs={"class": "form-check-input"}),
            "subjetivo": forms.Textarea(attrs={"class": "form-control", "rows": 2, "placeholder": "¿Cómo ha estado desde la última sesión? Dolor, sueño, actividades…"}),
            "objetivo": forms.Textarea(attrs={"class": "form-control", "rows": 2, "placeholder": "Rango de movimiento, fuerza, derrame, marcha…"}),
            "plan": forms.Textarea(attrs={"class": "form-control", "rows": 2, "placeholder": "Qué vas a progresar y qué vigilar."}),
            "ejercicios_casa": forms.Textarea(attrs={"class": "form-control", "rows": 3, "placeholder": "Sentadilla parcial 3×10\nPuente de glúteo 3×12"}),
            "proxima_cita": forms.DateInput(attrs={"type": "date", "class": "form-control"}, format="%Y-%m-%d"),
            "proxima_cita_hora": forms.TimeInput(attrs={"type": "time", "class": "form-control", "step": "900"}, format="%H:%M"),
        }

    def __init__(self, *args, mediciones_previas=None, **kwargs):
        super().__init__(*args, **kwargs)
        previas = list(mediciones_previas or [])
        nombres = [m.get("nombre", "") for m in previas]
        for i in range(1, self.MEDICIONES + 1):
            previo = previas[i - 1].get("valor") if i <= len(previas) else None
            self.fields[f"medicion_nombre_{i}"] = forms.CharField(
                required=False, max_length=60, label=f"Medición {i}",
                initial=nombres[i - 1] if i <= len(nombres) else "",
                widget=forms.TextInput(attrs={"class": "form-control", "placeholder": "Ej: Flexión rodilla (°)"}),
            )
            self.fields[f"medicion_valor_{i}"] = forms.DecimalField(
                required=False, max_digits=7, decimal_places=1, label="Valor",
                widget=forms.NumberInput(attrs={
                    "class": "form-control", "step": "0.5",
                    "placeholder": f"Última: {previo:g}" if previo is not None else "Valor",
                }),
            )

    def mediciones_campos(self):
        return [(self[f"medicion_nombre_{i}"], self[f"medicion_valor_{i}"]) for i in range(1, self.MEDICIONES + 1)]

    def clean(self):
        cleaned = super().clean()
        mediciones = []
        for i in range(1, self.MEDICIONES + 1):
            nombre = (cleaned.get(f"medicion_nombre_{i}") or "").strip()
            valor = cleaned.get(f"medicion_valor_{i}")
            if nombre and valor is None:
                self.add_error(f"medicion_valor_{i}", "Anota el valor o deja la medición en blanco.")
            elif valor is not None and not nombre:
                self.add_error(f"medicion_nombre_{i}", "Ponle nombre a esta medición.")
            elif nombre:
                mediciones.append({"nombre": nombre, "valor": float(valor)})
        cleaned["mediciones"] = mediciones
        return cleaned

    def save(self, commit=True):
        sesion = super().save(commit=False)
        sesion.tecnicas = self.cleaned_data.get("tecnicas") or []
        sesion.mediciones = self.cleaned_data.get("mediciones", [])
        if commit:
            sesion.save()
        return sesion


class PagoServicioKineForm(forms.ModelForm):
    class Meta:
        model = PagoServicioKine
        fields = ["metodo_pago", "comprobante_pago"]
        widgets = {
            "metodo_pago": forms.RadioSelect(),
            "comprobante_pago": forms.FileInput(attrs={"class": "form-control", "accept": ".jpg,.jpeg,.png,.webp,.pdf"}),
        }

    def clean(self):
        cleaned_data = super().clean()
        if cleaned_data.get("metodo_pago") == PagoServicioKine.MetodoPago.TRANSFERENCIA and not cleaned_data.get("comprobante_pago"):
            self.add_error("comprobante_pago", "Sube el comprobante de tu transferencia.")
        return cleaned_data

    def clean_comprobante_pago(self):
        comprobante = self.cleaned_data.get("comprobante_pago")
        return validar_comprobante(comprobante)


class NotaProfesionalForm(forms.ModelForm):
    """Registrar consulta: motivo, qué se hizo, recomendaciones y próxima cita (día y hora)."""

    TECNICAS_KINE = [
        "Ejercicio terapéutico", "Terapia manual", "Electroterapia (TENS)", "Ultrasonido",
        "Crioterapia", "Termoterapia", "Vendaje neuromuscular", "Masoterapia",
    ]
    TECNICAS_NUTRI = [
        "Evaluación antropométrica", "Bioimpedancia", "Recordatorio de 24 horas",
        "Educación alimentaria", "Ajuste de pauta", "Revisión de exámenes",
    ]

    tecnicas = forms.MultipleChoiceField(required=False, widget=forms.CheckboxSelectMultiple, label="Qué se hizo")

    class Meta:
        model = NotaProfesional
        fields = ["tipo", "texto", "tecnicas", "que_se_hizo", "recomendaciones", "recomendaciones_visibles", "proxima_cita", "proxima_cita_hora"]
        labels = {"proxima_cita": "Día", "proxima_cita_hora": "Hora"}
        widgets = {
            "tipo": forms.RadioSelect,
            "texto": forms.Textarea(attrs={"class": "form-control", "rows": 2, "placeholder": "¿Por qué viene hoy? ¿Cómo ha estado desde la última consulta?"}),
            "que_se_hizo": forms.Textarea(attrs={"class": "form-control", "rows": 3, "placeholder": "Qué trabajaste, con qué carga o parámetros, cómo respondió…"}),
            "recomendaciones": forms.Textarea(attrs={"class": "form-control", "rows": 3, "placeholder": "Una recomendación por línea"}),
            "recomendaciones_visibles": forms.CheckboxInput(attrs={"class": "form-check-input"}),
            "proxima_cita": forms.DateInput(attrs={"class": "form-control", "type": "date"}, format="%Y-%m-%d"),
            "proxima_cita_hora": forms.TimeInput(attrs={"class": "form-control", "type": "time", "step": "900"}, format="%H:%M"),
        }

    def __init__(self, *args, rol=None, **kwargs):
        super().__init__(*args, **kwargs)
        opciones = self.TECNICAS_NUTRI if rol == Usuario.Rol.NUTRICIONISTA else self.TECNICAS_KINE
        self.fields["tecnicas"].choices = [(t, t) for t in opciones]

    def clean(self):
        cleaned = super().clean()
        if cleaned.get("proxima_cita_hora") and not cleaned.get("proxima_cita"):
            self.add_error("proxima_cita", "Elige el día de la próxima cita.")
        return cleaned

    def save(self, commit=True):
        nota = super().save(commit=False)
        nota.tecnicas = self.cleaned_data.get("tecnicas") or []
        if commit:
            nota.save()
        return nota


class EvaluacionRapidaForm(forms.Form):
    """Evaluación física opcional dentro de la consulta: si se deja en blanco no se guarda nada."""

    peso_kg = forms.DecimalField(required=False, max_digits=5, decimal_places=1, label="Peso (kg)",
                                 widget=forms.NumberInput(attrs={"class": "form-control", "step": "0.1"}))
    grasa_porcentaje = forms.DecimalField(required=False, max_digits=4, decimal_places=1, label="% grasa",
                                          widget=forms.NumberInput(attrs={"class": "form-control", "step": "0.1"}))
    masa_muscular_kg = forms.DecimalField(required=False, max_digits=5, decimal_places=1, label="Masa muscular (kg)",
                                          widget=forms.NumberInput(attrs={"class": "form-control", "step": "0.1"}))

    def tiene_datos(self):
        return any(self.cleaned_data.get(c) is not None for c in self.fields)

    def clean(self):
        cleaned = super().clean()
        algo = any(cleaned.get(c) is not None for c in ("grasa_porcentaje", "masa_muscular_kg"))
        if algo and cleaned.get("peso_kg") is None:
            self.add_error("peso_kg", "Para guardar la evaluación anota al menos el peso.")
        return cleaned


class EvaluacionNutricionalForm(forms.ModelForm):
    """Evaluación nutricional en 4 pasos. El recordatorio de 24 horas, la frecuencia de
    consumo y los pliegues se piden como campos sueltos y se guardan como JSON."""

    factor_actividad = forms.TypedChoiceField(
        choices=[(str(f), f"{n} · ×{f}") for f, n in EvaluacionNutricional.FACTORES_ACTIVIDAD],
        coerce=Decimal, initial="1.550", widget=forms.RadioSelect, label="Actividad física",
    )
    ajuste_calorico = forms.TypedChoiceField(
        choices=EvaluacionNutricional.AJUSTES, coerce=int, initial=0, widget=forms.RadioSelect, label="Objetivo calórico",
    )

    class Meta:
        model = EvaluacionNutricional
        fields = [
            "tipo", "motivo", "objetivo", "enfermedades", "medicamentos", "alergias", "actividad_fisica", "sueno", "agua",
            "alcohol_tabaco", "peso_kg", "talla_cm", "cintura_cm", "cadera_cm", "grasa_pct", "masa_muscular_kg", "agua_pct",
            "grasa_visceral", "edad_metabolica", "sexo", "edad", "factor_actividad", "ajuste_calorico", "diagnostico", "adherencia",
        ]
        widgets = {
            "tipo": forms.RadioSelect,
            "objetivo": forms.RadioSelect,
            "sexo": forms.RadioSelect,
            "motivo": forms.Textarea(attrs={"class": "form-control", "rows": 2, "placeholder": "¿Qué quiere lograr? ¿Por qué consulta?"}),
            "diagnostico": forms.Textarea(attrs={"class": "form-control", "rows": 3, "placeholder": "Estado nutricional, hábitos a corregir…"}),
        }

    def __init__(self, *args, previa=None, medicion=None, anamnesis=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["objetivo"].choices = EvaluacionNutricional.Objetivo.choices
        self.fields["sexo"].choices = EvaluacionNutricional.Sexo.choices
        for nombre, campo in self.fields.items():
            if isinstance(campo.widget, (forms.TextInput, forms.NumberInput)):
                campo.widget.attrs.setdefault("class", "form-control")
        for nombre in ("peso_kg", "talla_cm", "cintura_cm", "cadera_cm", "grasa_pct", "masa_muscular_kg", "agua_pct"):
            self.fields[nombre].widget.attrs.update({"step": "0.1", "min": "0"})
        self.fields["adherencia"].widget.attrs.update({"min": "0", "max": "100", "placeholder": "Ej: 80"})

        # Datos que se repiten entre evaluaciones: se precargan desde la anterior.
        if previa and not self.is_bound:
            for campo in ("objetivo", "enfermedades", "medicamentos", "alergias", "actividad_fisica", "talla_cm", "sexo", "edad",
                          "factor_actividad", "ajuste_calorico"):
                valor = getattr(previa, campo)
                self.initial.setdefault(campo, str(valor) if campo == "factor_actividad" else valor)
            self.initial.setdefault("tipo", EvaluacionNutricional.Tipo.CONTROL)

        # Lo que ya midió el coach (balanza) y anotó en la anamnesis no se vuelve a preguntar.
        if medicion and not self.is_bound:
            for destino, origen in (("peso_kg", "peso_kg"), ("talla_cm", "altura_cm"), ("grasa_pct", "grasa_porcentaje"),
                                    ("grasa_visceral", "grasa_visceral"), ("edad_metabolica", "edad_biologica")):
                valor = getattr(medicion, origen)
                if valor is not None:
                    self.initial[destino] = valor
        if anamnesis and not self.is_bound:
            if anamnesis.sexo:
                self.initial.setdefault("sexo", anamnesis.sexo)
            if anamnesis.edad:
                self.initial.setdefault("edad", anamnesis.edad)
            if anamnesis.patologias:
                self.initial.setdefault("enfermedades", anamnesis.patologias)
            if anamnesis.tiene_alergias and anamnesis.alergias:
                self.initial.setdefault("alergias", anamnesis.alergias)

        for i, tiempo in enumerate(EvaluacionNutricional.TIEMPOS_COMIDA):
            self.fields[f"r24_hora_{i}"] = forms.CharField(
                required=False, max_length=5, label=f"Hora {tiempo}",
                widget=forms.TimeInput(attrs={"class": "form-control", "type": "time"}),
            )
            self.fields[f"r24_detalle_{i}"] = forms.CharField(
                required=False, max_length=300, label=tiempo,
                widget=forms.TextInput(attrs={"class": "form-control", "placeholder": "Qué comió y cuánto"}),
            )
        for clave, nombre in EvaluacionNutricional.GRUPOS_FRECUENCIA:
            self.fields[f"frec_{clave}"] = forms.TypedChoiceField(
                required=False, label=nombre, coerce=int, empty_value=None,
                choices=[(i, f) for i, f in enumerate(EvaluacionNutricional.FRECUENCIAS)], widget=forms.RadioSelect,
            )
        for clave, nombre in EvaluacionNutricional.PLIEGUES:
            self.fields[f"pliegue_{clave}"] = forms.DecimalField(
                required=False, max_digits=4, decimal_places=1, min_value=0, label=nombre,
                widget=forms.NumberInput(attrs={"class": "form-control pliegue", "step": "0.1", "min": "0"}),
            )

    # Grupos de campos para la plantilla.
    def anamnesis_campos(self):
        return [self[c] for c in ("enfermedades", "medicamentos", "alergias", "actividad_fisica", "sueno", "agua", "alcohol_tabaco")]

    def r24_filas(self):
        return [(t, self[f"r24_hora_{i}"], self[f"r24_detalle_{i}"]) for i, t in enumerate(EvaluacionNutricional.TIEMPOS_COMIDA)]

    def frecuencia_filas(self):
        return [self[f"frec_{clave}"] for clave, _ in EvaluacionNutricional.GRUPOS_FRECUENCIA]

    def pliegues_campos(self):
        return [self[f"pliegue_{clave}"] for clave, _ in EvaluacionNutricional.PLIEGUES]

    def medidas_campos(self):
        return [self[c] for c in ("peso_kg", "talla_cm", "cintura_cm", "cadera_cm")]

    def bio_campos(self):
        return [self[c] for c in ("grasa_pct", "masa_muscular_kg", "agua_pct", "grasa_visceral", "edad_metabolica")]

    def save(self, commit=True):
        ev = super().save(commit=False)
        ev.recordatorio_24h = [
            {"tiempo": t, "hora": self.cleaned_data.get(f"r24_hora_{i}") or "", "detalle": self.cleaned_data[f"r24_detalle_{i}"].strip()}
            for i, t in enumerate(EvaluacionNutricional.TIEMPOS_COMIDA) if self.cleaned_data.get(f"r24_detalle_{i}", "").strip()
        ]
        ev.frecuencia_consumo = {
            clave: self.cleaned_data[f"frec_{clave}"] for clave, _ in EvaluacionNutricional.GRUPOS_FRECUENCIA
            if self.cleaned_data.get(f"frec_{clave}") is not None
        }
        ev.pliegues = {
            clave: float(self.cleaned_data[f"pliegue_{clave}"]) for clave, _ in EvaluacionNutricional.PLIEGUES
            if self.cleaned_data.get(f"pliegue_{clave}") is not None
        }
        ev.calcular_requerimiento()
        if commit:
            ev.save()
        return ev


class PlanNutricionalForm(forms.ModelForm):
    """Plan por porciones de intercambio: una casilla por grupo y tiempo de comida."""

    class Meta:
        model = PlanNutricional
        fields = ["kcal_meta", "proteinas_meta", "recomendaciones"]
        widgets = {
            "kcal_meta": forms.NumberInput(attrs={"class": "form-control", "min": "800", "max": "6000", "step": "50"}),
            "proteinas_meta": forms.NumberInput(attrs={"class": "form-control", "min": "0", "max": "400"}),
            "recomendaciones": forms.Textarea(attrs={"class": "form-control", "rows": 3, "placeholder": "Una recomendación por línea"}),
        }

    def __init__(self, *args, base=None, **kwargs):
        super().__init__(*args, **kwargs)
        porciones = base.porciones if base else {}
        menu = base.menu if base else {}
        if base and not self.is_bound:
            self.initial.update({"kcal_meta": base.kcal_meta, "proteinas_meta": base.proteinas_meta, "recomendaciones": base.recomendaciones})
        for clave, _nombre, _kcal, _prot in PlanNutricional.GRUPOS:
            valores = list(porciones.get(clave, []))
            for i in range(len(PlanNutricional.TIEMPOS)):
                self.fields[f"p_{clave}_{i}"] = forms.IntegerField(
                    required=False, min_value=0, max_value=20, initial=valores[i] if i < len(valores) else 0,
                    widget=forms.NumberInput(attrs={"class": "form-control porcion", "min": "0", "max": "20"}),
                )
        for i, tiempo in enumerate(PlanNutricional.TIEMPOS):
            self.fields[f"menu_{i}"] = forms.CharField(
                required=False, max_length=300, label=tiempo, initial=menu.get(tiempo, ""),
                widget=forms.TextInput(attrs={"class": "form-control", "placeholder": "Ejemplo de lo que puede comer"}),
            )

    def filas(self):
        filas = []
        for clave, nombre, kcal, prot in PlanNutricional.GRUPOS:
            filas.append({"nombre": nombre, "kcal": kcal, "prot": prot,
                          "campos": [self[f"p_{clave}_{i}"] for i in range(len(PlanNutricional.TIEMPOS))]})
        return filas

    def menu_campos(self):
        return [self[f"menu_{i}"] for i in range(len(PlanNutricional.TIEMPOS))]

    def save(self, commit=True):
        plan = super().save(commit=False)
        plan.porciones = {
            clave: [self.cleaned_data.get(f"p_{clave}_{i}") or 0 for i in range(len(PlanNutricional.TIEMPOS))]
            for clave, _n, _k, _p in PlanNutricional.GRUPOS
        }
        plan.menu = {t: self.cleaned_data.get(f"menu_{i}", "").strip() for i, t in enumerate(PlanNutricional.TIEMPOS)
                     if self.cleaned_data.get(f"menu_{i}", "").strip()}
        if commit:
            plan.save()
        return plan


class RegistroDatosForm(RutValidoMixin, forms.ModelForm):
    """Paso 1 del registro público: datos personales, sin contraseña todavía."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['email'].required = True
        self.fields['telefono'].required = True

    class Meta:
        model = Usuario
        fields = ["rut", "nombre", "apellido", "email", "telefono"]
        labels = {"telefono": "Teléfono"}
        widgets = {
            "rut": forms.TextInput(attrs={"class": "form-control", "placeholder": "12345678-9"}),
            "nombre": forms.TextInput(attrs={"class": "form-control"}),
            "apellido": forms.TextInput(attrs={"class": "form-control"}),
            "email": forms.EmailInput(attrs={"class": "form-control"}),
            "telefono": forms.TextInput(attrs={"class": "form-control", "placeholder": "+56 9 1234 5678"}),
        }


class CrearContrasenaForm(forms.Form):
    """Paso 2 del registro público: solo la contraseña de acceso."""

    acepta_terminos = forms.BooleanField(label="Acepto los términos y la política de privacidad.", required=True)

    password1 = forms.CharField(
        label="Contraseña", widget=forms.PasswordInput(attrs={"class": "form-control"}),
    )
    password2 = forms.CharField(
        label="Confirmar contraseña", widget=forms.PasswordInput(attrs={"class": "form-control"}),
    )

    def clean_password1(self):
        password1 = self.cleaned_data.get("password1")
        if password1:
            validate_password(password1)
        return password1

    def clean(self):
        cleaned_data = super().clean()
        p1, p2 = cleaned_data.get("password1"), cleaned_data.get("password2")
        if p1 and p2 and p1 != p2:
            self.add_error("password2", "Las contraseñas no coinciden.")
        return cleaned_data


class ComprobanteForm(forms.ModelForm):
    class Meta:
        model = Pago
        fields = ["comprobante"]
        widgets = {
            "comprobante": forms.FileInput(attrs={"class": "form-control", "accept": ".jpg,.jpeg,.png,.webp,.pdf"}),
        }

    def clean_comprobante(self):
        comprobante = self.cleaned_data.get("comprobante")
        return validar_comprobante(comprobante)


class FotoGaleriaForm(forms.ModelForm):
    class Meta:
        model = FotoGaleria
        fields = ["titulo", "imagen", "orden", "activo"]
        widgets = {
            "titulo": forms.TextInput(attrs={"class": "form-control"}),
            "imagen": forms.ClearableFileInput(attrs={"class": "form-control", "accept": "image/*"}),
            "orden": forms.NumberInput(attrs={"class": "form-control"}),
            "activo": forms.CheckboxInput(attrs={"class": "form-check-input"}),
        }


RUT_RE = re.compile(r"^\d{7,8}-[\dK]$")
CARGOS_CON_CUENTA = {
    MiembroEquipo.Cargo.KINESIOLOGO: Usuario.Rol.KINESIOLOGO,
    MiembroEquipo.Cargo.NUTRICIONISTA: Usuario.Rol.NUTRICIONISTA,
    MiembroEquipo.Cargo.PERSONAL_TRAINER: Usuario.Rol.COACH,
}


class MiembroEquipoForm(forms.ModelForm):
    rut = forms.CharField(
        required=False, label="RUT (usuario para iniciar sesión)",
        widget=forms.TextInput(attrs={"class": "form-control", "placeholder": "12345678-9"}),
        help_text="Obligatorio para Kinesiólogo o Nutricionista: se le crea una cuenta con ese rol.",
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.order_fields(["nombre", "cargo", "rut"])
        if self.instance.usuario_id:
            self.fields["rut"].initial = self.instance.usuario.rut
            self.fields["rut"].disabled = True
            self.fields["rut"].help_text = "Ya tiene una cuenta creada con este RUT."

    def clean(self):
        cleaned = super().clean()
        if cleaned.get("cargo") in CARGOS_CON_CUENTA and not self.instance.usuario_id:
            rut = (cleaned.get("rut") or "").replace(".", "").replace(" ", "").upper()
            if not rut:
                self.add_error("rut", "Ingresa el RUT para crear su cuenta.")
            elif not RUT_RE.match(rut):
                self.add_error("rut", "Formato de RUT inválido. Ej: 12345678-9")
            elif Usuario.objects.filter(rut=rut).exists():
                self.add_error("rut", "Ya existe un usuario con ese RUT.")
            else:
                cleaned["rut"] = rut
        return cleaned

    class Meta:
        model = MiembroEquipo
        fields = ["nombre", "cargo", "foto", "bio", "instagram_url", "orden", "activo"]
        widgets = {
            "nombre": forms.TextInput(attrs={"class": "form-control"}),
            "cargo": forms.Select(attrs={"class": "form-select"}),
            "foto": forms.ClearableFileInput(attrs={"class": "form-control", "accept": "image/*"}),
            "bio": forms.Textarea(attrs={"class": "form-control", "rows": 2, "placeholder": "Especialista en fuerza y acondicionamiento."}),
            "instagram_url": forms.URLInput(attrs={"class": "form-control", "placeholder": "https://instagram.com/..."}),
            "orden": forms.NumberInput(attrs={"class": "form-control"}),
            "activo": forms.CheckboxInput(attrs={"class": "form-check-input"}),
        }


class ConfiguracionSitioForm(forms.ModelForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for nombre in ('hero_imagen', 'horas_cancelacion', 'terminos', 'privacidad'):
            self.fields[nombre].widget.attrs['class'] = 'form-control'
        for nombre in ('terminos', 'privacidad'):
            self.fields[nombre].widget.attrs['rows'] = 5

    class Meta:
        model = ConfiguracionSitio
        fields = [
            "nombre_gimnasio", "logo", "hero_imagen", "hero_titulo", "hero_subtitulo", "horas_cancelacion", "terminos", "privacidad",
            "quienes_somos", "horario_semana", "horario_finde",
            "instagram_url", "whatsapp",
            "direccion", "telefono_contacto", "email_contacto",
            "banco", "tipo_cuenta", "numero_cuenta", "titular_cuenta", "rut_titular", "email_transferencia",
        ]
        widgets = {
            "nombre_gimnasio": forms.TextInput(attrs={"class": "form-control", "placeholder": "Iron Temple Gym"}),
            "logo": forms.ClearableFileInput(attrs={"class": "form-control", "accept": "image/*"}),
            "hero_titulo": forms.TextInput(attrs={"class": "form-control", "placeholder": "Haz que tu cuerpo sea un mejor lugar para ti"}),
            "hero_subtitulo": forms.TextInput(attrs={"class": "form-control", "placeholder": "Entrenamiento, seguimiento y pagos en un solo lugar."}),
            "quienes_somos": forms.Textarea(attrs={"class": "form-control", "rows": 5}),
            "horario_semana": forms.TextInput(attrs={"class": "form-control", "placeholder": "Lun a Vie 06:00 - 23:00"}),
            "horario_finde": forms.TextInput(attrs={"class": "form-control", "placeholder": "Sáb y Dom 08:00 - 20:00"}),
            "instagram_url": forms.URLInput(attrs={"class": "form-control", "placeholder": "https://instagram.com/tu_gimnasio"}),
            "whatsapp": forms.TextInput(attrs={"class": "form-control", "placeholder": "56912345678"}),
            "direccion": forms.TextInput(attrs={"class": "form-control", "placeholder": "Av. Siempre Viva 123, Santiago"}),
            "telefono_contacto": forms.TextInput(attrs={"class": "form-control"}),
            "email_contacto": forms.EmailInput(attrs={"class": "form-control"}),
            "banco": forms.TextInput(attrs={"class": "form-control"}),
            "tipo_cuenta": forms.TextInput(attrs={"class": "form-control", "placeholder": "Cuenta corriente"}),
            "numero_cuenta": forms.TextInput(attrs={"class": "form-control"}),
            "titular_cuenta": forms.TextInput(attrs={"class": "form-control"}),
            "rut_titular": forms.TextInput(attrs={"class": "form-control"}),
            "email_transferencia": forms.EmailInput(attrs={"class": "form-control"}),
        }


class PlanForm(forms.ModelForm):
    class Meta:
        model = Plan
        fields = ["nombre", "descripcion", "precio", "duracion_meses", "activo"]
        widgets = {
            "nombre": forms.TextInput(attrs={"class": "form-control"}),
            "descripcion": forms.Textarea(attrs={"class": "form-control", "rows": 3}),
            "precio": forms.NumberInput(attrs={"class": "form-control", "step": "1"}),
            "duracion_meses": forms.NumberInput(attrs={"class": "form-control"}),
            "activo": forms.CheckboxInput(attrs={"class": "form-check-input"}),
        }


class MembresiaForm(forms.ModelForm):
    class Meta:
        model = Membresia
        fields = ["usuario", "plan", "fecha_inicio", "fecha_fin", "estado"]
        widgets = {
            "usuario": forms.Select(attrs={"class": "form-select"}),
            "plan": forms.Select(attrs={"class": "form-select"}),
            "fecha_inicio": forms.DateInput(attrs={"class": "form-control", "type": "date"}),
            "fecha_fin": forms.DateInput(attrs={"class": "form-control", "type": "date"}),
            "estado": forms.Select(attrs={"class": "form-select"}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["plan"].queryset = Plan.objects.filter(activo=True)
        self.fields["usuario"].queryset = Usuario.objects.filter(rol=Usuario.Rol.SOCIO)

    def clean(self):
        datos = super().clean()
        inicio, fin = datos.get("fecha_inicio"), datos.get("fecha_fin")
        if inicio and fin and fin < inicio:
            self.add_error("fecha_fin", "La fecha final debe ser igual o posterior al inicio.")
        return datos


class PagoForm(forms.ModelForm):
    def clean(self):
        datos = super().clean()
        if datos.get("monto") is not None and datos["monto"] <= 0:
            self.add_error("monto", "El monto debe ser mayor que cero.")
        if datos.get("periodo") and not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", datos["periodo"]):
            self.add_error("periodo", "Usa un período válido en formato AAAA-MM.")
        if self.instance.pk and (self.instance.huella_cobro or self.instance.mercadopago_payment_id) and self.changed_data:
            raise forms.ValidationError("Este pago tiene un cobro en línea. Requiere conciliación antes de modificarlo.")
        if datos.get("estado") == Pago.Estado.PAGADO and not datos.get("fecha_pago"):
            self.add_error("fecha_pago", "Indica cuándo se recibió el pago.")
        return datos

    class Meta:
        model = Pago
        fields = ["membresia", "periodo", "monto", "fecha_vencimiento", "fecha_pago", "estado"]
        widgets = {
            "membresia": forms.Select(attrs={"class": "form-select"}),
            "periodo": forms.TextInput(attrs={"class": "form-control", "placeholder": "2026-08"}),
            "monto": forms.NumberInput(attrs={"class": "form-control", "step": "1"}),
            "fecha_vencimiento": forms.DateInput(attrs={"class": "form-control", "type": "date"}),
            "fecha_pago": forms.DateInput(attrs={"class": "form-control", "type": "date"}),
            "estado": forms.Select(attrs={"class": "form-select"}),
        }


class EjercicioForm(forms.ModelForm):
    class Meta:
        model = Ejercicio
        fields = ["nombre", "descripcion", "grupo_muscular", "video_url", "activo"]
        widgets = {
            "nombre": forms.TextInput(attrs={"class": "form-control"}),
            "descripcion": forms.Textarea(attrs={"class": "form-control", "rows": 3}),
            "grupo_muscular": forms.Select(attrs={"class": "form-select"}),
            "video_url": forms.URLInput(attrs={"class": "form-control", "placeholder": "https://www.youtube.com/watch?v=..."}),
            "activo": forms.CheckboxInput(attrs={"class": "form-check-input"}),
        }


class RutinaForm(forms.ModelForm):
    def __init__(self, *args, operador=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["usuario"].queryset = socios_del_operador(operador) if operador else Usuario.objects.filter(rol=Usuario.Rol.SOCIO)

    class Meta:
        model = Rutina
        fields = ["usuario", "nombre", "objetivo", "activa"]
        widgets = {
            "usuario": forms.Select(attrs={"class": "form-select"}),
            "nombre": forms.TextInput(attrs={"class": "form-control", "placeholder": "Rutina de fuerza - Semana 1"}),
            "objetivo": forms.TextInput(attrs={"class": "form-control", "placeholder": "Ganar masa muscular"}),
            "activa": forms.CheckboxInput(attrs={"class": "form-check-input"}),
        }


class SocioRutinaForm(forms.ModelForm):
    class Meta:
        model = Rutina
        fields = ["nombre", "objetivo"]
        widgets = {
            "nombre": forms.TextInput(attrs={"class": "form-control", "placeholder": "Mi rutina de piernas"}),
            "objetivo": forms.TextInput(attrs={"class": "form-control", "placeholder": "Ganar fuerza"}),
        }


class EjercicioSelectConZona(forms.Select):
    """A <select> whose <option>s carry a data-zona attribute (grupo_muscular),
    so a template can filter them client-side with zone chips."""

    def __init__(self, *args, **kwargs):
        self.zona_por_id = {}
        super().__init__(*args, **kwargs)

    def create_option(self, name, value, label, selected, index, subindex=None, attrs=None):
        option = super().create_option(name, value, label, selected, index, subindex, attrs)
        zona = self.zona_por_id.get(str(value))
        if zona:
            option["attrs"]["data-zona"] = zona
        return option


class RutinaEjercicioForm(forms.ModelForm):
    class Meta:
        model = RutinaEjercicio
        fields = ["ejercicio", "series", "repeticiones", "peso_objetivo", "descanso_segundos", "orden", "notas"]
        widgets = {
            "ejercicio": EjercicioSelectConZona(attrs={"class": "form-select ejercicio-select"}),
            "series": forms.NumberInput(attrs={"class": "form-control"}),
            "repeticiones": forms.TextInput(attrs={"class": "form-control"}),
            "peso_objetivo": forms.NumberInput(attrs={"class": "form-control", "step": "0.5", "min": "0", "placeholder": "kg"}),
            "descanso_segundos": forms.NumberInput(attrs={"class": "form-control", "step": "15", "min": "0"}),
            "orden": forms.NumberInput(attrs={"class": "form-control"}),
            "notas": forms.TextInput(attrs={"class": "form-control"}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        queryset = Ejercicio.objects.filter(activo=True)
        self.fields["ejercicio"].queryset = queryset
        self.fields["ejercicio"].widget.zona_por_id = {str(e.pk): e.grupo_muscular for e in queryset}

    def has_changed(self):
        # Series/repeticiones/orden carry model defaults, so an untouched extra
        # row would otherwise look "changed" and fail validation on a blank
        # ejercicio. Only treat a row as filled in once an ejercicio is picked.
        return bool(self.data.get(self.add_prefix("ejercicio")))


RutinaEjercicioFormSet = inlineformset_factory(
    Rutina,
    RutinaEjercicio,
    form=RutinaEjercicioForm,
    extra=3,
    can_delete=True,
)


class SerieRegistradaForm(forms.ModelForm):
    class Meta:
        model = SerieRegistrada
        fields = ["peso", "repeticiones", "rpe", "completada"]
        widgets = {
            "peso": forms.NumberInput(attrs={"class": "form-control form-control-sm", "step": "0.5", "min": "0", "inputmode": "decimal"}),
            "repeticiones": forms.NumberInput(attrs={"class": "form-control form-control-sm", "min": "0", "inputmode": "numeric"}),
            "completada": forms.CheckboxInput(attrs={"class": "form-check-input set-check"}),
            "rpe": forms.NumberInput(attrs={"class": "form-control", "min": "1", "max": "10", "inputmode": "numeric", "placeholder": "Opcional"}),
        }

    def clean_peso(self):
        peso = self.cleaned_data["peso"]
        if peso < 0:
            raise forms.ValidationError("El peso no puede ser negativo.")
        return peso


SerieRegistradaFormSet = modelformset_factory(
    SerieRegistrada,
    form=SerieRegistradaForm,
    extra=0,
)


class ProductoForm(forms.ModelForm):
    class Meta:
        model = Producto
        fields = ["nombre", "descripcion", "precio", "stock", "imagen", "activo"]
        widgets = {
            "nombre": forms.TextInput(attrs={"class": "form-control"}),
            "descripcion": forms.Textarea(attrs={"class": "form-control", "rows": 3}),
            "precio": forms.NumberInput(attrs={"class": "form-control", "step": "1"}),
            "stock": forms.NumberInput(attrs={"class": "form-control"}),
            "imagen": forms.ClearableFileInput(attrs={"class": "form-control", "accept": "image/*"}),
            "activo": forms.CheckboxInput(attrs={"class": "form-check-input"}),
        }


class ServicioAdicionalForm(forms.ModelForm):
    class Meta:
        model = ServicioAdicional
        fields = ["nombre", "descripcion", "precio", "activo", "rol_profesional"]
        widgets = {
            "nombre": forms.TextInput(attrs={"class": "form-control", "placeholder": "Kinesiólogo"}),
            "descripcion": forms.Textarea(attrs={"class": "form-control", "rows": 3}),
            "precio": forms.NumberInput(attrs={"class": "form-control", "step": "1"}),
            "activo": forms.CheckboxInput(attrs={"class": "form-check-input"}),
            "rol_profesional": forms.Select(attrs={"class": "form-select"}),
        }


class ConsejoForm(forms.ModelForm):
    class Meta:
        model = Consejo
        fields = ["tipo", "categoria", "texto", "activo"]
        widgets = {
            "tipo": forms.Select(attrs={"class": "form-select"}),
            "categoria": forms.Select(attrs={"class": "form-select"}),
            "texto": forms.Textarea(attrs={"class": "form-control", "rows": 2}),
            "activo": forms.CheckboxInput(attrs={"class": "form-check-input"}),
        }


class UsuarioPasswordResetForm(PasswordResetForm):
    """Recuperar contraseña por correo. En este modelo "is_active" es una propiedad sobre
    el campo "activo", así que se filtra por ese campo en vez de usar el filtro de Django."""

    email = forms.EmailField(
        label="Correo registrado", max_length=254,
        widget=forms.EmailInput(attrs={"class": "form-control", "autocomplete": "email", "placeholder": "tu@correo.cl"}),
    )

    def get_users(self, email):
        for usuario in Usuario.objects.filter(email__iexact=email, activo=True):
            if usuario.has_usable_password():
                yield usuario


SI_NO = [(True, "Sí"), (False, "No")]


class AnamnesisForm(forms.ModelForm):
    """Ficha de ingreso que llena el coach (la hoja "Anamnesis SaiyaGYM")."""

    class Meta:
        model = Anamnesis
        exclude = ["socio", "actualizada_por", "actualizada"]
        widgets = {
            "sexo": forms.RadioSelect,
            "fecha_nacimiento": forms.DateInput(attrs={"type": "date", "class": "form-control"}, format="%Y-%m-%d"),
            "contacto_emergencia": forms.TextInput(attrs={"class": "form-control", "placeholder": "Nombre y teléfono"}),
            "profesion": forms.TextInput(attrs={"class": "form-control"}),
            "tiene_alergias": forms.RadioSelect(choices=SI_NO),
            "alergias": forms.TextInput(attrs={"class": "form-control", "placeholder": "Medicamentos, alimentos…"}),
            "patologias": forms.TextInput(attrs={"class": "form-control", "placeholder": "Diabetes, hipertensión… o Ninguna"}),
            "lesiones": forms.TextInput(attrs={"class": "form-control", "placeholder": "Ej: Artrosis de cadera derecha"}),
            "primera_vez_gimnasio": forms.RadioSelect(choices=SI_NO),
            "actividad_fisica": forms.RadioSelect,
            "transporte": forms.TextInput(attrs={"class": "form-control", "placeholder": "Caminando, bus, auto, bicicleta…"}),
            "horas_trabajo": forms.NumberInput(attrs={"class": "form-control", "step": "0.5", "min": "0", "max": "24", "inputmode": "decimal"}),
            "horas_sueno": forms.NumberInput(attrs={"class": "form-control", "step": "0.5", "min": "0", "max": "24", "inputmode": "decimal"}),
            "comidas_dia": forms.NumberInput(attrs={"class": "form-control", "min": "0", "max": "12", "inputmode": "numeric"}),
            "frutas_verduras": forms.RadioSelect,
            "alcohol": forms.RadioSelect(choices=SI_NO),
            "alcohol_cantidad": forms.TextInput(attrs={"class": "form-control"}),
            "fuma": forms.RadioSelect(choices=SI_NO),
            "fuma_cantidad": forms.TextInput(attrs={"class": "form-control", "placeholder": "Ej: una cajetilla"}),
            "alimentacion_sana": forms.RadioSelect,
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Los campos de opciones no muestran la opción vacía "---------".
        for nombre in ("sexo", "actividad_fisica", "frutas_verduras", "alimentacion_sana"):
            self.fields[nombre].choices = [c for c in self.fields[nombre].choices if c[0]]
        for nombre in ("tiene_alergias", "primera_vez_gimnasio", "alcohol", "fuma"):
            self.fields[nombre].required = False


class EvaluacionFisicaForm(forms.ModelForm):
    """Una columna de la tabla de mediciones: los datos de la balanza de bioimpedancia."""

    class Meta:
        model = EvaluacionFisica
        fields = ["fecha", "altura_cm", "peso_kg", "grasa_porcentaje", "musculo_porcentaje", "kcal",
                  "edad_biologica", "grasa_visceral", "notas"]
        widgets = {
            "fecha": forms.DateInput(attrs={"type": "date", "class": "form-control"}, format="%Y-%m-%d"),
            "altura_cm": forms.NumberInput(attrs={"class": "form-control", "step": "0.5", "min": "50", "max": "250", "inputmode": "decimal", "placeholder": "150"}),
            "peso_kg": forms.NumberInput(attrs={"class": "form-control", "step": "0.1", "min": "20", "max": "350", "inputmode": "decimal"}),
            "grasa_porcentaje": forms.NumberInput(attrs={"class": "form-control", "step": "0.1", "min": "1", "max": "75", "inputmode": "decimal"}),
            "musculo_porcentaje": forms.NumberInput(attrs={"class": "form-control", "step": "0.1", "min": "5", "max": "75", "inputmode": "decimal"}),
            "kcal": forms.NumberInput(attrs={"class": "form-control", "min": "500", "max": "5000", "inputmode": "numeric"}),
            "edad_biologica": forms.NumberInput(attrs={"class": "form-control", "min": "10", "max": "100", "inputmode": "numeric"}),
            "grasa_visceral": forms.NumberInput(attrs={"class": "form-control", "min": "1", "max": "60", "inputmode": "numeric"}),
            "notas": forms.TextInput(attrs={"class": "form-control", "placeholder": "Opcional"}),
        }
