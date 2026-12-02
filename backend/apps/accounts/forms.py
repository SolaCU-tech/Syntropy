from django import forms


class SignupForm(forms.Form):
    """Extra sign-up fields. The spec asks only for a name (section 16, step 1)."""

    first_name = forms.CharField(max_length=150, label="Your name")

    def signup(self, request, user) -> None:
        user.first_name = self.cleaned_data["first_name"].strip()
        user.save(update_fields=["first_name"])
