from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import User
from django.contrib.auth.views import LoginView
from .forms import StyledAuthenticationForm
from django.views.decorators.cache import never_cache
from django.urls import reverse_lazy
from django.contrib.auth import login
from django.contrib import messages
from django.http import FileResponse, Http404
from django.utils import timezone
from datetime import timedelta
from django.db.models import Q
from decimal import Decimal
from pathlib import Path


from .forms import BorrowerDocumentsForm
from .models import Borrower, Loan, Payment


def landing_page(request):
    return render(request, "loans/landing.html")

# def register(request):
#     if request.method == "POST":
#         user = User.objects.create_user(
#             username=request.POST['username'],
#             email=request.POST['email'],
#             password=request.POST['password']
#         )

#         Borrower.objects.create(
#             user=user,
#             name=request.POST['name'],
#             phone=request.POST['phone'],
#             address=request.POST['address'],
#         )

#         login(request, user)
#         return redirect('loan_list')

#     return render(request, 'loans/register.html')
def register(request):
    if request.method == "POST":
       
        username = request.POST['username'].strip().replace(" ", "_")
        email = request.POST.get('email', '').strip()
        password = request.POST['password']

        if User.objects.filter(username=username).exists():
            messages.error(request, "This username is already taken.")
            return render(request, 'loans/register.html')

        if User.objects.filter(email=email).exists():
            messages.error(request, "An account with this email already exists.")
            return render(request, 'loans/register.html')

        try:
            user = User.objects.create_user(
                username=username,
                email=email,
                password=password
            )

            Borrower.objects.create(
                user=user,
                name=request.POST['name'],
                phone=request.POST['phone'],
                address=request.POST['address'],
            )

            # Log the user in and redirect
            login(request, user)
            messages.success(request, f"Welcome {username}! Your account was created successfully.")
            return redirect('loan_list')

        except Exception as e:
            messages.error(request, f"An error occurred: {e}")
            return render(request, 'loans/register.html')

    return render(request, 'loans/register.html')


@login_required
@never_cache
def apply_for_loan(request):
    if request.user.is_superuser:
        messages.error(request, "Admins cannot apply for loans.")
        return redirect("loan_list")
    
    borrower = get_object_or_404(Borrower, user=request.user)
    total_loans = Loan.objects.filter(
        borrower=borrower,
        is_paid=False
        ).count()

    if total_loans >= 10:
        messages.error(request, "You have reached the maximum of 10 loan applications excluding the paid ones.")
        return redirect("loan_list") 
    
    has_previous_loan = Loan.objects.filter(borrower=borrower).exists()

    if request.method == "POST":
        if not has_previous_loan:
            documents_form = BorrowerDocumentsForm(
                request.POST,
                request.FILES,
                instance=borrower,
            )
            if (
                not request.FILES.get("national_id_image")
                or not request.FILES.get("residence_map_image")
            ):
                messages.error(
                    request,
                    "National ID and Residence Map are required for your first loan."
                )
                return redirect("apply_for_loan")
            if not documents_form.is_valid():
                messages.error(
                    request,
                    "Upload valid JPEG, PNG, or WebP documents no larger than 5 MB each."
                )
                return redirect("apply_for_loan")
            documents_form.save()
        amount = request.POST.get("amount")
        due_date = timezone.now().date() + timedelta(days=30)

        Loan.objects.create(
            borrower=borrower,
            amount=amount,
            due_date=due_date,
            status='pending'
        )

        messages.success(request, "Loan application submitted successfully.")
        return redirect("loan_list")

    return render(
        request,
        "loans/apply_loan.html",
        {
            "has_previous_loan": has_previous_loan,
            "borrower": borrower
        }
    )

@login_required
@never_cache
def loan_list(request):    
    borrower = request.user.borrower
    three_days_ago = timezone.now().date() - timedelta(days=3)

    loans = Loan.objects.filter(
        borrower=borrower
    ).filter(
        Q(is_paid=False) | Q(paid_date__gte=three_days_ago)
    ).order_by('-id')

    active_loans = loans.filter(is_paid=False)
    active_loan_count = active_loans.count()
    outstanding_balance = sum(
        (loan.remaining_balance() for loan in active_loans),
        Decimal("0.00"),
    )

    status_filter = request.GET.get("status", "")
    today = timezone.now().date()
    if status_filter == "paid":
        loans = loans.filter(is_paid=True)
    elif status_filter == "overdue":
        loans = loans.filter(is_paid=False, due_date__lt=today)
    elif status_filter == "due_soon":
        loans = loans.filter(
            is_paid=False,
            due_date__gte=today,
            due_date__lte=today + timedelta(days=7),
        )
    elif status_filter in {"pending", "approved", "rejected"}:
        loans = loans.filter(status=status_filter)

    paid_loans_exist = Loan.objects.filter(
        borrower=borrower,
        is_paid=True
    ).exists()

    return render(request, "loans/loan_list.html", {
        "loans": loans,
        "paid_loans_exist": paid_loans_exist,
        "status_filter": status_filter,
        "active_loan_count": active_loan_count,
        "outstanding_balance": outstanding_balance,
    })


@login_required
@never_cache
def make_payment(request, loan_id):
    loan = get_object_or_404(Loan, id=loan_id, borrower__user=request.user)

    if loan.is_paid:
        messages.info(request, "This loan has already been paid.")
        return redirect("loan_list")

    if request.method == "POST":
        amount = float(request.POST.get("amount"))

        if amount <= 0:
            messages.error(request, "Payment amount must be positive.")
        elif amount > loan.remaining_balance():
            messages.error(request, "Payment cannot exceed remaining balance.")
        else:
            # Create the payment
            Payment.objects.create(
                loan=loan,
                amount_paid=amount
            )

            # Update is_paid if loan is fully repaid
            if loan.remaining_balance() == 0:
                loan.paid_date = timezone.now().date()
                loan.is_paid = True
                loan.save()

            messages.success(request, "Payment submitted successfully.")
            return redirect("loan_list")

    return render(request, "loans/make_payment.html", {"loan": loan})




@login_required
@never_cache
def payment_history(request, loan_id):
    loan = get_object_or_404(Loan, id=loan_id, borrower__user=request.user)
    payments = loan.payment_set.order_by('date_paid')  # ensure chronological order

    running_balance = loan.amount
    payment_list = []

    for payment in payments:
        running_balance -= payment.amount_paid
        payment_list.append({
            'date_paid': payment.date_paid,
            'amount_paid': payment.amount_paid,
            'remaining_balance': running_balance
        })

    return render(request, "loans/payment_history.html", {
        'loan': loan,
        'payments': payment_list,
        'total_paid': loan.total_paid(),
        'remaining_balance': loan.remaining_balance(),
    })

@login_required
@never_cache
def dashboard(request):
    borrower = request.user.borrower
    loans = borrower.loan_set.all()

    total_loans = loans.count()
    total_loaned_amount = sum(loan.amount for loan in loans)
    total_paid = sum(loan.total_paid() for loan in loans)
    total_remaining = sum(loan.remaining_balance() for loan in loans)
    overdue_loans = [loan for loan in loans if loan.is_overdue()]
    today = timezone.now().date()
    upcoming_due_count = loans.filter(
        is_paid=False,
        due_date__gte=today,
        due_date__lte=today + timedelta(days=7),
    ).count()

    return render(request, 'loans/dashboard.html', {
        'loans': loans,
        'total_loans': total_loans,
        'total_loaned_amount': total_loaned_amount,
        'total_paid': total_paid,
        'total_remaining': total_remaining,
        'overdue_loans': overdue_loans,
        'upcoming_due_count': upcoming_due_count,
    })
@login_required
@never_cache
def upload_documents(request):
    borrower = get_object_or_404(Borrower, user=request.user)
    form = BorrowerDocumentsForm(
        request.POST or None,
        request.FILES or None,
        instance=borrower,
    )

    if request.method == "POST":
        has_upload = any(
            request.FILES.get(field_name)
            for field_name in ("national_id_image", "residence_map_image")
        )
        if not has_upload:
            messages.error(request, "Choose at least one document to upload.")
        elif not form.is_valid():
            messages.error(
                request,
                "Upload valid JPEG, PNG, or WebP documents no larger than 5 MB each."
            )
        else:
            form.save()
            messages.success(request, "Documents updated successfully.")
            return redirect("upload_documents")

    return render(request, "upload_documents.html", {
        "borrower": borrower,
        "form": form,
    })


@login_required
def borrower_document(request, borrower_id, document_type):
    borrower = get_object_or_404(Borrower, pk=borrower_id)
    if not request.user.is_staff and borrower.user_id != request.user.id:
        raise Http404

    document_fields = {
        "national_id": "national_id_image",
        "residence_map": "residence_map_image",
    }
    field_name = document_fields.get(document_type)
    if field_name is None:
        raise Http404

    document = getattr(borrower, field_name)
    if not document or not document.storage.exists(document.name):
        raise Http404

    try:
        file_handle = document.open("rb")
    except FileNotFoundError:
        raise Http404

    response = FileResponse(
        file_handle,
        as_attachment=True,
        filename=Path(document.name).name,
        content_type="application/octet-stream",
    )
    response["Cache-Control"] = "private, no-store"
    response["X-Content-Type-Options"] = "nosniff"
    return response



# class CustomLoginView(LoginView):
#     template_name = 'registration/login.html'
#     authentication_form = StyledAuthenticationForm
    
# class CustomLoginView(LoginView):
#     template_name = 'registration/login.html'
#     authentication_form = StyledAuthenticationForm
#     redirect_authenticated_user = True

#     def get_success_url(self):
#         return self.request.GET.get('next') or '/loan_list/'
class CustomLoginView(LoginView):
    template_name = 'registration/login.html'
    authentication_form = StyledAuthenticationForm
    redirect_authenticated_user = True
    success_url = reverse_lazy('loan_list')