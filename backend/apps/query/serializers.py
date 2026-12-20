from rest_framework import serializers


class QueryRequestSerializer(serializers.Serializer):
    query = serializers.JSONField(
        help_text="A query AST (spec section 10): table, where, select or group_by and "
        "measures, related, order_by, limit. Fields are SSD field IDs; via follows links; "
        "related reaches the records of another table that belong to each record."
    )


class QueryColumnSerializer(serializers.Serializer):
    key = serializers.CharField(
        help_text="g0.. for groups, m0.. for measures, s0.. fields, r0.. related columns."
    )
    label = serializers.CharField()
    role = serializers.ChoiceField(choices=["dimension", "measure", "field"])
    type = serializers.CharField(
        help_text="A logical type, or money, count, period (a date bucket) or reference."
    )
    field_id = serializers.CharField(allow_null=True)
    table_id = serializers.CharField(allow_null=True)
    currency = serializers.CharField(allow_null=True)
    scale = serializers.IntegerField(allow_null=True)
    bucket = serializers.CharField(allow_null=True)
    agg = serializers.CharField(allow_null=True)


class QueryResultSerializer(serializers.Serializer):
    columns = QueryColumnSerializer(many=True)
    rows = serializers.ListField(
        child=serializers.DictField(),
        help_text="One object per row keyed by column key (plus id for record lists). "
        "Money and decimals are strings; references are {id, title}.",
    )
    truncated = serializers.BooleanField(help_text="True when more rows matched than limit.")
    query = serializers.JSONField(help_text="The query as understood, with defaults removed.")


class AskRequestSerializer(serializers.Serializer):
    question = serializers.CharField(max_length=300, trim_whitespace=True)


class AskResponseSerializer(serializers.Serializer):
    outcome = serializers.ChoiceField(choices=["answer", "clarify", "cannot_answer"])
    question = serializers.CharField()
    interpretation = serializers.CharField(allow_blank=True)
    title = serializers.CharField(allow_blank=True)
    chart = serializers.CharField()
    query = serializers.JSONField(allow_null=True, help_text="The query AST that was run.")
    result = QueryResultSerializer(allow_null=True)
    clarify_question = serializers.CharField(allow_null=True)
    options = serializers.ListField(child=serializers.CharField())
    message = serializers.CharField(allow_null=True)
    substitution = serializers.CharField(
        allow_null=True, required=False, help_text="What was answered instead, and why."
    )


class AskExamplesSerializer(serializers.Serializer):
    examples = serializers.ListField(child=serializers.CharField())
