from django.db import migrations


def restock_links(apps, schema_editor):
    notices = apps.get_model('notifications', 'Notification').objects.using(schema_editor.connection.alias)
    stock = notices.filter(kind__in=('low_stock', 'out_of_stock'), dedupe_key__startswith='low_stock:variant:')
    for key in stock.order_by().values_list('dedupe_key', flat=True).distinct():
        variant_id = key.rsplit(':', 1)[-1]
        if variant_id.isdecimal():
            stock.filter(dedupe_key=key).update(url=f'/medicine/?restock={variant_id}')


class Migration(migrations.Migration):
    dependencies = [('notifications', '0004_link_appointment_notifications')]
    operations = [migrations.RunPython(restock_links, migrations.RunPython.noop)]
