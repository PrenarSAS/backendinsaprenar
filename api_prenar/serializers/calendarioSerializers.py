from rest_framework import serializers
from api_prenar.models import Calendario, Pedido
from decimal import Decimal, ROUND_HALF_UP

try:
    from api_prenar.models import Producto  # id, name, color, unit_price, discounted_unit_price
except Exception:
    Producto = None  # Evita romper import si el nombre difiere; ver nota en _get_product_from_catalog

class ProductionItemSerializer(serializers.Serializer):
    fecha = serializers.DateField()
    # Puede venir vacío o no presente (registro sin pedido)
    pedido_id = serializers.IntegerField(required=False, allow_null=True)
    referencia = serializers.IntegerField()
    programacion_cantidad = serializers.IntegerField(min_value=0)
    produccion = serializers.IntegerField(min_value=0)

    # Campos calculados (opcionales, el backend los rellena)
    name = serializers.CharField(required=False, allow_blank=True)
    color = serializers.CharField(required=False, allow_blank=True)
    valor_unitario = serializers.DecimalField(max_digits=12, decimal_places=2, required=False)
    total_programacion = serializers.DecimalField(max_digits=14, decimal_places=2, required=False)
    saldo = serializers.IntegerField(required=False)
    name_pedido = serializers.CharField(required=False, allow_blank=True)


class CalendarioSerializer(serializers.ModelSerializer):
    production = ProductionItemSerializer(many=True)
    pending_product_balance = serializers.JSONField(required=False)

    class Meta:
        model = Calendario
        fields = [
            'id',
            'start_date',
            'end_date',
            'production',
            'pending_product_balance',
            'observation',
            'email_user',
            'registration_date',
        ]
        read_only_fields = ['pending_product_balance', 'registration_date']

    # ----------------- Helpers -----------------

    def _money(self, value):
        """Redondeo financiero a 2 decimales (Decimal)."""
        return Decimal(value).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)

    def _get_product_from_order(self, pedido_id: int, referencia: int):
        """
        Busca el producto en Pedido.products (lista de dicts) por 'referencia'.
        Espera llaves: referencia, name, color, vr_unitario, vr_unitario_descuento, descuento_total, iva
        """
        try:
            pedido = Pedido.objects.get(id=pedido_id)
        except Pedido.DoesNotExist:
            raise serializers.ValidationError(f"Pedido {pedido_id} no existe.")

        prods = pedido.products
        if not isinstance(prods, list):
            raise serializers.ValidationError(
                f"El pedido {pedido_id} no tiene un JSON de productos válido."
            )

        for p in prods:
            if int(p.get('referencia', -1)) == int(referencia):
                return {
                    'name': p.get('name', ''),
                    'color': p.get('color', ''),
                    'vr_unitario': Decimal(p.get('vr_unitario', 0) or 0),
                    'vr_unitario_descuento': Decimal(p.get('vr_unitario_descuento', 0) or 0),
                    'descuento_total': Decimal(p.get('descuento_total', 0) or 0),  # %
                    'iva': Decimal(p.get('iva', 0) or 0),  # %
                    'order_code': pedido.order_code or '',
                }

        raise serializers.ValidationError(
            f"La referencia {referencia} no existe en los productos del pedido {pedido_id}."
        )

    def _get_product_from_catalog(self, referencia: int):
        """
        Modo SIN PEDIDO: usa la 'referencia' como ID del catálogo general (Producto.id).
        Mapea unit_price -> vr_unitario y discounted_unit_price -> vr_unitario_descuento.
        """
        if Producto is None:
            raise serializers.ValidationError(
                "No fue posible acceder al modelo de productos del catálogo (ver import de 'Producto')."
            )

        try:
            prod = Producto.objects.get(id=referencia)
        except Producto.DoesNotExist:
            raise serializers.ValidationError(f"Producto de catálogo con id={referencia} no existe.")

        unit_price = getattr(prod, 'unit_price', None)
        discounted_unit_price = getattr(prod, 'discounted_unit_price', None)

        return {
            'name': getattr(prod, 'name', ''),
            'color': getattr(prod, 'color', ''),
            'vr_unitario': Decimal(unit_price or 0),
            'vr_unitario_descuento': Decimal(discounted_unit_price or 0),
            'descuento_total': Decimal('0'),
            'iva': Decimal('0'),
        }

    def _compute_items_and_balance(self, items_in):
        """
        Recibe items validados (con fechas como date y cantidades como int),
        calcula campos y devuelve:
          - items_out: lista de dicts JSON-serializables
          - pending_balance: lista de dicts JSON-serializables
        """
        items_out = []
        saldo_por_ref = {}

        for it in items_in:
            fecha = it['fecha']                         # date
            pedido_id = it.get('pedido_id', None)       # int | None
            referencia = it['referencia']               # int
            prog = int(it['programacion_cantidad'])
            prod_cant = int(it['produccion'])

            # Obtener info del producto según haya o no pedido
            if pedido_id is not None:
                prod = self._get_product_from_order(pedido_id, referencia)
                order_code = prod.get('order_code', '')
            else:
                prod = self._get_product_from_catalog(referencia)
                order_code = ''

            base = prod['vr_unitario_descuento'] if prod['vr_unitario_descuento'] > 0 else prod['vr_unitario']

            # Descuento
            desc_pct = prod['descuento_total']
            val_desc = base * (Decimal('1') - (desc_pct / Decimal('100'))) if desc_pct > 0 else base

            # IVA
            iva_pct = prod['iva']
            val_final = val_desc * (Decimal('1') + (iva_pct / Decimal('100'))) if iva_pct > 0 else val_desc

            val_final = self._money(val_final)
            total_prog = self._money(val_final * Decimal(prog))
            saldo = prog - prod_cant

            # Acumular saldo por referencia
            saldo_por_ref[referencia] = saldo_por_ref.get(referencia, 0) + saldo

            # **IMPORTANTE**: convertir a JSON-friendly antes de meter a JSONField
            items_out.append({
                "fecha": fecha.isoformat(),               # str
                "pedido_id": pedido_id,                   # int | None
                "referencia": referencia,                 # int
                "name": prod['name'],                     # str
                "color": prod['color'],                   # str
                "valor_unitario": float(val_final),       # float
                "programacion_cantidad": prog,            # int
                "total_programacion": float(total_prog),  # float
                "produccion": prod_cant,                  # int
                "saldo": saldo,                            # int
                "name_pedido": order_code,
            })

        pending_balance = [
            {"referencia": ref, "total_general": total}
            for ref, total in saldo_por_ref.items()
        ]

        return items_out, pending_balance

    # ----------------- create -----------------

    def create(self, validated_data):
        items_in = validated_data.pop('production', [])
        items_out, pending_balance = self._compute_items_and_balance(items_in)

        instance = Calendario.objects.create(
            start_date=validated_data['start_date'],
            end_date=validated_data['end_date'],
            production=items_out,                         # JSON puro
            pending_product_balance=pending_balance,      # JSON puro
            observation=validated_data.get('observation', ''),
            email_user=validated_data['email_user'],
        )
        return instance

    # ----------------- update -----------------

    def update(self, instance, validated_data):
        """
        Hace exactamente lo mismo que create, pero asignando sobre 'instance'.
        Asegura convertir fechas a str y Decimals a float ANTES de guardar en JSONField,
        para evitar 'Object of type date is not JSON serializable'.
        """
        # Campos simples
        instance.start_date = validated_data.get('start_date', instance.start_date)
        instance.end_date = validated_data.get('end_date', instance.end_date)
        instance.observation = validated_data.get('observation', instance.observation)
        instance.email_user = validated_data.get('email_user', instance.email_user)

        # Recalcular production y pending_product_balance si vienen en el payload
        if 'production' in validated_data:
            items_in = validated_data['production']
            items_out, pending_balance = self._compute_items_and_balance(items_in)
            instance.production = items_out                    # JSON puro
            instance.pending_product_balance = pending_balance # JSON puro

        instance.save()
        return instance

class CalendarioListSerializer(serializers.ModelSerializer):
    class Meta:
        model = Calendario
        fields = [
            'id',
            'start_date',
            'end_date',
            'production',
            'pending_product_balance',
            'observation',
            'email_user',
            'registration_date',
        ]

class CalendarioTipo1Serializer(serializers.ModelSerializer):
    order_code = serializers.SerializerMethodField()
    name = serializers.SerializerMethodField()
    color_producto=serializers.SerializerMethodField()
    class Meta:
        model = Calendario
        fields = ['id','calendar_date', 'expected_date', 'id_pedido','order_code', 'id_producto','name','color_producto', 'amount', 'machine', 'state', 'observation']
    def get_order_code(self, obj):
        return obj.id_pedido.order_code if obj.id_pedido else None
    def get_name(self, obj):
        return obj.id_producto.name if obj.id_producto else None
    def get_color_producto(self, obj):
        return obj.id_producto.color if obj.id_producto else None

class CalendarioTipo2Serializer(serializers.ModelSerializer):
    order_code = serializers.SerializerMethodField()
    name = serializers.SerializerMethodField()
    color_producto=serializers.SerializerMethodField()
    class Meta:
        model = Calendario
        fields = ['id','calendar_date', 'expected_date', 'id_pedido', 'order_code', 'id_producto','name','color_producto', 'amount', 'dispatch_time', 'state', 'observation']
    def get_order_code(self, obj):
        return obj.id_pedido.order_code if obj.id_pedido else None
    def get_name(self, obj):
        return obj.id_producto.name if obj.id_producto else None
    def get_color_producto(self, obj):
        return obj.id_producto.color if obj.id_producto else None
