from django.db import models

class Calendario(models.Model):
    id=models.AutoField(primary_key=True)
    start_date=models.DateField()
    end_date=models.DateField()
    production=models.JSONField()
    pending_product_balance=models.JSONField()
    observation=models.CharField(max_length=255, null=True, blank=True)
    email_user=models.EmailField()
    registration_date=models.DateField(auto_now_add=True)