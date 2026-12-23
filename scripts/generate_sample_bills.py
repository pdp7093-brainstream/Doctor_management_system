if __name__ == "__main__":
    import os
    import sys
    from pathlib import Path

    import django

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'doctor_mgmt.settings')
    django.setup()

    from appointment.models import Visit
    from billing.views import generate_bill_from_visit

    visit = Visit.objects.last()
    print("Visit:", visit)
    bill = generate_bill_from_visit(visit)
    print("Bill generated:", bill)
