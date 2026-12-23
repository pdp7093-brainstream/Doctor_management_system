from django import forms
from django.core.exceptions import ValidationError

MAX_FILE_SIZE_MB = 5
MAX_FILE_SIZE_BYTES = MAX_FILE_SIZE_MB * 1024 * 1024


class PatientImportForm(forms.Form):
    file = forms.FileField(
        label="Select File",
        widget=forms.ClearableFileInput(attrs={
            "class": "form-control",
            "accept": ".csv, .xlsx, .xlsm, application/vnd.openxmlformats-officedocument.spreadsheetml.sheet, text/csv",
        }),
        help_text=f"CSV or Excel (.xlsx) file, maximum {MAX_FILE_SIZE_MB} MB."
    )

    def clean_file(self):
        uploaded_file = self.cleaned_data.get("file")
        if not uploaded_file:
            raise ValidationError("Please select a file to upload.")

        filename = uploaded_file.name.lower()
        if not (filename.endswith(".csv") or filename.endswith(".xlsx") or filename.endswith(".xlsm")):
            raise ValidationError("Invalid file format. Please upload a .csv or .xlsx file.")

        if uploaded_file.size > MAX_FILE_SIZE_BYTES:
            raise ValidationError(f"File size exceeds {MAX_FILE_SIZE_MB} MB. Please upload a smaller file.")

        return uploaded_file


class StaffPhotoField(forms.ImageField):
    def to_python(self, data):
        if data and data.size > 2 * 1024 * 1024:
            raise ValidationError('Choose a photo up to 2 MB.')
        photo = super().to_python(data)
        if photo and (photo.image.format not in ('JPEG', 'PNG', 'WEBP')
                      or not photo.name.lower().endswith(('.jpg', '.jpeg', '.png', '.webp'))):
            raise ValidationError('Choose a JPG, PNG or WebP photo.')
        return photo


class StaffProfileForm(forms.Form):
    first_name = forms.CharField(max_length=150)
    last_name = forms.CharField(max_length=150, required=False)
    username = forms.CharField(max_length=150, help_text='Used to log in')
    email = forms.EmailField(max_length=254, required=False)
    phone = forms.CharField(max_length=15, required=False, widget=forms.TextInput(attrs={'type': 'tel'}))
    profile_picture = StaffPhotoField(required=False, widget=forms.FileInput(attrs={
        'id': 'profile_picture', 'accept': 'image/jpeg,image/png,image/webp', 'hidden': True,
        'form': 'personal-form', 'aria-describedby': 'photo-error',
    }), error_messages={'invalid_image': 'Choose a valid JPG, PNG or WebP photo.'})

    def __init__(self, member, *args, **kwargs):
        self.user = member.user
        super().__init__(*args, initial={
            'first_name': self.user.first_name, 'last_name': self.user.last_name,
            'username': self.user.username, 'email': self.user.email, 'phone': member.phone,
        }, **kwargs)
        for field in self.fields.values():
            field.widget.attrs['class'] = 'form-control patient-input'

    def clean_username(self):
        username = self.cleaned_data['username']
        if type(self.user).objects.exclude(pk=self.user.pk).filter(username=username).exists():
            raise ValidationError('Username already exists.')
        return username

    def clean_email(self):
        email = self.cleaned_data['email'].lower()
        if email and type(self.user).objects.exclude(pk=self.user.pk).filter(email__iexact=email).exists():
            raise ValidationError('Email already exists.')
        return email
