from .models import Buyer
from admin_panel.models import Category
from typing import Optional, Dict


def current_buyer(request) -> Dict[str, any]:
    buyer_id = request.session.get("buyer_id")
    buyer = None
    if buyer_id:
        try:
            buyer = Buyer.objects.get(id=buyer_id)
        except Buyer.DoesNotExist:
            buyer = None
    
    categories = Category.objects.filter(status=True)
    return {
        "current_buyer": buyer,
        "categories": categories
    }
