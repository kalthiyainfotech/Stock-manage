import razorpay
from decimal import Decimal
from django.conf import settings
from django.shortcuts import render, redirect
from django.contrib import messages
from django.contrib.auth.hashers import make_password, check_password
from django.views.decorators.cache import never_cache
from functools import wraps
from .models import Buyer, CartItem, Order, OrderItem, WishlistItem, Address
from admin_panel.models import ProductVariant, ProductImage, Blogs, Contact
from django.utils import timezone
from django.db import transaction
from django.db.models import F, OuterRef, Subquery, Sum, Q, Max
from django.core.paginator import Paginator
import random
import string
from django.http import JsonResponse
from asgiref.sync import async_to_sync
from channels.layers import get_channel_layer


def buyer_login_required(view_func):
    @wraps(view_func)
    def wrapper(request, *args, **kwargs):
        if not request.session.get("buyer_id"):
            messages.error(request, "Please login to access this page", extra_tags="buyer")
            return redirect("by_login")
        return view_func(request, *args, **kwargs)
    return wrapper

def _safe_image_url(image_field):
    try:
        if not image_field:
            return None
        name = getattr(image_field, "name", None)
        storage = getattr(image_field, "storage", None)
        if not name or not storage:
            return None
        if not storage.exists(name):
            return None
        return image_field.url
    except Exception:
        return None

def _resolve_shop_image_url(product, variant=None):
    if variant is not None:
        image_url = _safe_image_url(getattr(variant, "image", None))
        if image_url:
            return image_url
            
    # Then fall back to product image
    image_url = _safe_image_url(getattr(product, "image", None))
    if image_url:
        return image_url
    try:
        other_v = ProductVariant.objects.filter(
            product=product,
            image__isnull=False
        ).exclude(image='').order_by('-id').first()
        image_url = _safe_image_url(getattr(other_v, "image", None)) if other_v else None
        if image_url:
            return image_url
    except Exception:
        pass
    try:
        product_img = ProductImage.objects.filter(product=product).order_by("id").first()
        image_url = _safe_image_url(getattr(product_img, "image", None)) if product_img else None
        if image_url:
            return image_url
    except Exception:
        pass
    return None

def by_register(request):
    if request.method == "POST":
        first_name = request.POST.get("first_name")
        last_name = request.POST.get("last_name")
        name = f"{first_name} {last_name}".strip()
        email = request.POST.get("email")
        password = request.POST.get("password")

        if Buyer.objects.filter(email=email).exists():
            
            return redirect("by_register")

        buyer = Buyer(
            name=name,
            email=email,
            password=make_password(password)
        )
        buyer.save()

        
        return redirect("by_login")

    return render(request, "by_register.html")

def by_login(request):
    if request.method == "POST":
        email = request.POST.get("email")
        password = request.POST.get("password")

        try:
            buyer = Buyer.objects.get(email=email)

            if check_password(password, buyer.password):
                request.session["buyer_id"] = buyer.id
                request.session["buyer_name"] = buyer.name
                request.session["buyer_email"] = buyer.email
                return redirect("by_index")

            else:
                messages.error(request, "Invalid password", extra_tags="buyer")

        except Buyer.DoesNotExist:
            messages.error(request, "Buyer not found", extra_tags="buyer")

    return render(request, "by_login.html")

@never_cache
def by_index(request):
    from admin_panel.models import Category, Product, ProductImage, Slider, ProductVariant
    
    # Fetch active sliders for the homepage
    sliders = Slider.objects.filter(status=True).order_by('order', '-created_at')
    
    categories_qs = Category.objects.filter(status=True).order_by('name')
    cards = []
    for c in categories_qs:
        image_url = None
        p = Product.objects.filter(brand__subcetegory__category=c, status=True).order_by('-id').first()
        if p and p.image:
            try:
                image_url = p.image.url
            except Exception:
                image_url = None
        if not image_url and p:
            pi = ProductImage.objects.filter(product=p).order_by('-id').first()
            if pi and pi.image:
                try:
                    image_url = pi.image.url
                except Exception:
                    image_url = None
        cards.append({
            'id': c.id,
            'name': c.name,
            'image_url': image_url
        })

    # Fetch top high-price products, one from each category (Seasonal Edit)
    categories = Category.objects.all()
    top_per_category = []
    
    for cat in categories:
        # Get highest priced variant in this category
        best_v = ProductVariant.objects.filter(
            product__brand__subcetegory__category=cat,
            product__status=True
        ).select_related(
            'product', 'color', 'size',
            'product__brand__subcetegory',
            'product__brand__subcetegory__category'
        ).order_by('-price').first()
        
        if best_v:
            top_per_category.append(best_v)
            
    # Sort these candidates by price descending and take top 4
    top_per_category.sort(key=lambda x: x.price, reverse=True)
    selected_variants = top_per_category[:4]
    
    trending_products = []
    for variant in selected_variants:
        variant.calculated_image_url = _resolve_shop_image_url(variant.product, variant)
        try:
            sub_name = variant.product.brand.subcetegory.name
            color_name = variant.color.name
            if color_name.startswith('#'):
                variant.category_info = sub_name
            else:
                variant.category_info = f"{sub_name} · {color_name}"
        except Exception:
            variant.category_info = variant.product.brand.subcetegory.category.name if hasattr(variant.product.brand.subcetegory, 'category') else "Luxury Selection"
        trending_products.append(variant)

    # Fetch T-shirt products for the new Showcase Slider
    tshirt_products = list(Product.objects.filter(
        Q(name__icontains='t-shirt') | Q(name__icontains='tshirt') | Q(name__icontains='top') | Q(brand__subcetegory__category__name__icontains='shirt'),
        status=True
    ).prefetch_related('variants', 'variants__color', 'variants__gallery_images', 'images')[:5])
    
    if not tshirt_products:
        tshirt_products = list(Product.objects.filter(status=True).prefetch_related('variants', 'variants__color', 'variants__gallery_images', 'images')[:5])
        
    tshirt_showcase = []
    from admin_panel.models import ProductVariant
    for p in tshirt_products:
        # Get all variants grouped by color to show different color variants
        processed_colors = set()
        for v in p.variants.all():
            color_name = v.color.name if v.color else "Standard"
            if color_name not in processed_colors:
                processed_colors.add(color_name)
                # Primary image for this variant
                img_url = _safe_image_url(getattr(v, 'image', None))
                if img_url:
                    tshirt_showcase.append({
                        'product_id': p.id,
                        'variant_id': v.id,
                        'product_slug': p.slug,
                        'variant_uid': v.uid,
                        'name': p.name,
                        'color_name': color_name,
                        'price': v.price,
                        'image_url': img_url,
                        'type': 'primary'
                    })

    # Fetch products for the marquee slider
    all_variants = ProductVariant.objects.select_related('product').filter(product__status=True, stock__gt=0).order_by('-id')
    marquee_products = []
    seen_products = set()
    for v in all_variants:
        if v.product_id not in seen_products:
            img_url = _resolve_shop_image_url(v.product, v)
            if img_url:
                marquee_products.append({
                    'variant_id': v.id,
                    'product_slug': v.product.slug,
                    'variant_uid': v.uid,
                    'image_url': img_url
                })
                seen_products.add(v.product_id)
        if len(marquee_products) >= 12:
            break

    blogs = Blogs.objects.all().order_by('-date')[:3]

    return render(request,'by_index.html', {
        'home_categories': cards,
        'sliders': sliders,
        'trending_products': trending_products,
        'tshirt_showcase': tshirt_showcase,
        'marquee_products': marquee_products,
        'blogs': blogs
    })

@never_cache
def by_blog(request):
    from admin_panel.models import Blogs
    # Basic search
    q = request.GET.get('q', '').strip()
    blogs_qs = Blogs.objects.all().order_by('-date')
    
    if q:
        blogs_qs = blogs_qs.filter(
            Q(title__icontains=q) | 
            Q(des__icontains=q) | 
            Q(by__icontains=q)
        )
    
    return render(request, 'by_blog.html', {
        'blog_list': blogs_qs,
        'q': q
    })

@never_cache
def by_blog_detail(request, blog_id):
    from admin_panel.models import Blogs
    try:
        blog = Blogs.objects.get(id=blog_id)
        # Fetch 2 other recent blogs as suggestions
        other_blogs = Blogs.objects.exclude(id=blog_id).order_by('-date')[:2]
    except Blogs.DoesNotExist:
        return redirect('by_blog')
    
    return render(request, 'by_blog_detail.html', {
        'blog': blog,
        'other_blogs': other_blogs
    })

@never_cache
def by_home(request):
    return render(request, 'by_home.html')

@never_cache
def by_product(request, product_slug, variant_uid):
    try:
        variant = ProductVariant.objects.select_related(
            'product',
            'product__brand',
            'product__brand__subcetegory',
            'product__brand__subcetegory__category',
            'color',
            'size'  
        ).get(uid=variant_uid, product__slug=product_slug, product__status=True)
    except ProductVariant.DoesNotExist:
        return redirect('by_shop')
    product = variant.product
    gallery = list(getattr(product, 'images', []).all()) if hasattr(product, 'images') else []
    variants = ProductVariant.objects.select_related('color', 'size').filter(product=product)
    colors = {}
    sizes = {}
    # extra info maps to support UI logic
    variants_info = {}
    size_map = {}
    for v in variants:
        colors.setdefault(v.color.id, {'id': v.color.id, 'name': v.color.name, 'variants': []})
        sizes.setdefault(v.size.id, {'id': v.size.id, 'name': v.size.name, 'variants': []})
        colors[v.color.id]['variants'].append(v.id)
        sizes[v.size.id]['variants'].append(v.id)
        variants_info[v.id] = {
            'id': v.id,
            'color_id': v.color.id,
            'size_id': v.size.id,
            'stock': v.stock,
            'price': float(v.price),
            'image_url': _safe_image_url(getattr(v, 'image', None)) or '',
        }
        size_map.setdefault(v.color.id, {}).setdefault(v.size.id, {'id': v.id, 'stock': v.stock})

    def _valid_color_entry(entry):
        n = (entry.get('name') or '').strip().lower()
        return bool(n) and n != 'default'

    def _valid_size_entry(entry):
        n = (entry.get('name') or '').strip().lower()
        return bool(n) and n not in ['default', 'none', '-', '']

    visible_colors = {cid: c for cid, c in colors.items() if _valid_color_entry(c)}
    visible_sizes = {sid: s for sid, s in sizes.items() if _valid_size_entry(s)}

    from admin_panel.models import VariantImage
    
    gallery_annotated = []
    # Add Product generic gallery mapped to all variant colors as fallback
    # We use all variant colors (even those named 'default') for internal mapping
    all_cids = list(colors.keys())
    
    seen_urls = {} # url -> entry in gallery_annotated

    def add_to_annotated(url, color_ids, is_main=False):
        if not url: return
        
        # Consistent URL for keying
        url_key = url.strip()
        file_name = url_key.split('/')[-1].split('?')[0] # Remove query params if any
        
        existing = seen_urls.get(url_key)
        if not existing:
            # Fallback: check if another entry has the same filename (different URL format/relative vs absolute)
            for key, entry in seen_urls.items():
                if key.split('/')[-1].split('?')[0] == file_name:
                    existing = entry
                    break

        if existing:
            # update existing entry color_ids
            existing_cids = set(existing['color_ids'])
            existing_cids.update(color_ids)
            existing['color_ids'] = list(existing_cids)
            if is_main: 
                existing['is_main'] = True
        else:
            entry = {
                'url': url,
                'color_ids': list(set(color_ids)),
                'is_main': is_main
            }
            gallery_annotated.append(entry)
            seen_urls[url_key] = entry

    # 1. Variant specific images (Color-based) - Process each color separately
    color_processed_for_images = set()
    for v in variants:
        cid = v.color.id
        if cid not in all_cids: continue
        
        # Track this color to avoid processing images from multiple sizes of the same color
        if cid in color_processed_for_images:
            continue
        
        v_main_url = _safe_image_url(getattr(v, 'image', None))
        v_gallery = list(v.gallery_images.all())
        
        if v_main_url or v_gallery:
            color_processed_for_images.add(cid)
            
            # Main variant image - strictly for THIS color only
            if v_main_url:
                add_to_annotated(v_main_url, [cid], is_main=True)
            
            # Gallery images for this variant - also strictly for THIS color
            for vi in v_gallery:
                v_gallery_url = _safe_image_url(getattr(vi, 'image', None))
                if v_gallery_url:
                    add_to_annotated(v_gallery_url, [cid])

    # 2. Main Product Image (Default) - Only use if no variant-specific images exist
    product_main_url = _safe_image_url(getattr(product, 'image', None))
    if product_main_url:
        # Check if this main image filename matches any variant image
        matched_color_ids = []
        p_img_name = product.image.name.split('/')[-1]
        
        for v in variants:
            if v.image:
                v_img_name = v.image.name.split('/')[-1]
                # If product main image matches a variant image, it belongs to that color
                if v_img_name == p_img_name and v.color.id in all_cids:
                    matched_color_ids.append(v.color.id)
        
        # If it matches specific variants, only show for those colors
        # Otherwise, it's a generic product image, show for all colors as fallback
        target_cids = list(set(matched_color_ids)) if matched_color_ids else all_cids
        
        # IMPORTANT: Only add product main image if we don't already have variant images for these colors
        # Check if any existing entry has these colors and is marked as main
        should_add = True
        for existing in gallery_annotated:
            if existing.get('is_main') and existing.get('url') != product_main_url:
                # There's already a variant main image for some/all of these colors
                overlapping_colors = set(existing.get('color_ids', [])) & set(target_cids)
                if overlapping_colors:
                    should_add = False
                    break
        
        if should_add:
            add_to_annotated(product_main_url, target_cids, is_main=True)

    # 3. Extra Product generic images - shown for all colors
    for img in gallery:
        try:
            product_gallery_url = _safe_image_url(getattr(img, 'image', None))
            if product_gallery_url:
                add_to_annotated(product_gallery_url, all_cids)
        except Exception:
            pass
    
    # Optional backward-compatible dictionary depending on template structure
    # Use all cids here to ensure JS doesn't break for single/default variants
    images_by_color = {cid: [] for cid in colors.keys()}
    for item in gallery_annotated:
        for cid in item.get('color_ids', []):
            if cid in images_by_color:
                images_by_color[cid].append(item['url'])
    specs = []
    try:
        from admin_panel.models import VariantSpec
        specs = list(VariantSpec.objects.filter(variant=variant).values('name', 'value'))
    except Exception:
        specs = []
    discount_percent = None
    try:
        if product.base_price and product.base_price > variant.price:
            discount_percent = int(round((float(product.base_price) - float(variant.price)) / float(product.base_price) * 100))
    except Exception:
        discount_percent = None
    initial_main_image_url = product_main_url or _safe_image_url(getattr(variant, 'image', None))
    if not initial_main_image_url and gallery_annotated:
        color_matched = next((g for g in gallery_annotated if variant.color.id in g.get('color_ids', [])), None)
        initial_main_image_url = (color_matched or gallery_annotated[0]).get('url')

    # Fetch Related Products (same category)
    related_products_qs = ProductVariant.objects.select_related(
        'product', 'product__brand'
    ).filter(
        product__brand__subcetegory__category=product.brand.subcetegory.category,
        product__status=True,
        stock__gt=0
    ).exclude(product=product).values('product_id').annotate(first_id=Max('id')).values('first_id')

    related_variants = ProductVariant.objects.select_related(
        'product', 'product__brand'
    ).filter(id__in=related_products_qs)[:10]

    for rv in related_variants:
        rv.calculated_image_url = _resolve_shop_image_url(rv.product, rv)

    # Fetch Reviews
    from .models import ProductReview
    from django.db.models import Avg
    reviews = ProductReview.objects.filter(variant__product=product).select_related('buyer')
    avg_rating_dict = reviews.aggregate(Avg('rating'))
    avg_rating = avg_rating_dict['rating__avg']
    if avg_rating:
        avg_rating = round(avg_rating, 1)
    else:
        avg_rating = 0
    
    # Check if current user can review (must have purchased the product and not reviewed yet)
    can_review = False
    buyer_id = request.session.get("buyer_id")
    if buyer_id:
        has_purchased = OrderItem.objects.filter(
            order__buyer_id=buyer_id, 
            variant__product=product,
            order__status='delivered'
        ).exists()
        has_reviewed = ProductReview.objects.filter(buyer_id=buyer_id, variant__product=product).exists()
        if has_purchased and not has_reviewed:
            can_review = True

    context = {
        'variant': variant,
        'product': product,
        'gallery': gallery,
        'colors': visible_colors.values(),
        'sizes': visible_sizes.values(),
        'specs': specs,
        'discount_percent': discount_percent,
        'variants_info': variants_info,
        'size_map': size_map,
        'images_by_color': images_by_color,
        'gallery_annotated': gallery_annotated,
        'initial_main_image_url': initial_main_image_url,
        'related_products': related_variants,
        'reviews': reviews,
        'avg_rating': avg_rating,
        'can_review': can_review,
    }
    return render(request, 'by_product.html', context)

@never_cache
@buyer_login_required
def add_review(request, variant_id):
    from .models import ProductReview
    if request.method == "POST":
        buyer_id = request.session.get("buyer_id")
        rating = request.POST.get("rating")
        comment = request.POST.get("comment")
        
        try:
            variant = ProductVariant.objects.get(id=variant_id)
            
            has_purchased = OrderItem.objects.filter(
                order__buyer_id=buyer_id, 
                variant__product=variant.product,
                order__status='delivered'
            ).exists()
            
            if not has_purchased:
                messages.error(request, "You can only review items that have been successfully delivered to you.")
            elif ProductReview.objects.filter(buyer_id=buyer_id, variant__product=variant.product).exists():
                messages.error(request, "You have already reviewed this product.")
            else:
                ProductReview.objects.create(
                    buyer_id=buyer_id,
                    variant=variant,
                    rating=rating,
                    comment=comment
                )
                messages.success(request, "Thank you for your review!")
        except Exception as e:
            messages.error(request, f"Error adding review: {str(e)}")
            
    return redirect(request.META.get('HTTP_REFERER', 'by_index'))

@never_cache
def by_contact(request):
    if request.method == "POST":
        first_name = request.POST.get("fname", "").strip()
        last_name = request.POST.get("lname", "").strip()
        email = request.POST.get("email", "").strip()
        message_text = request.POST.get("message", "").strip()

        if first_name and email and message_text:
            Contact.objects.create(
                first_name=first_name,
                last_name=last_name,
                email=email,
                message=message_text,
            )
            messages.success(request, "Your message has been sent successfully.")
        else:
            messages.error(request, "Please fill all required fields.")

        return redirect("by_contact")

    return render(request, 'by_contact.html')

@never_cache
def by_shop(request):
    unique_variant_ids = ProductVariant.objects.filter(
        product__status=True,
        stock__gt=0
    ).values('product_id').annotate(first_id=Max('id')).values('first_id')

    base_qs = ProductVariant.objects.select_related(
        'product',
        'product__brand',
        'product__brand__subcetegory',
        'product__brand__subcetegory__category'
    ).prefetch_related('specs').filter(
        id__in=unique_variant_ids
    ).order_by('-id')

    price_min = base_qs.order_by('price').values_list('price', flat=True).first() or 0
    price_max = base_qs.order_by('-price').values_list('price', flat=True).first() or 0

    category_id = request.GET.get('category')
    subcategory_id = request.GET.get('subcategory')
    if category_id == 'None': category_id = None
    if subcategory_id == 'None': subcategory_id = None
    
    q = (request.GET.get('q') or '').strip()
    min_price = request.GET.get('min')
    max_price = request.GET.get('max')
    colors_selected = request.GET.getlist('colors')
    sizes_selected = request.GET.getlist('sizes')
    brands_selected = request.GET.getlist('brands')
    sort = request.GET.get('sort') or 'recommended'

    qs = base_qs
    
    # 1. Search
    if q:
        qs = qs.filter(
            Q(product__name__icontains=q) |
            Q(product__brand__name__icontains=q) |
            Q(product__brand__subcetegory__name__icontains=q) |
            Q(product__brand__subcetegory__category__name__icontains=q)
        )
    
    # 2. Category
    if category_id:
        qs = qs.filter(product__brand__subcetegory__category_id=category_id)
        
    # 3. Subcategory
    if subcategory_id:
        qs = qs.filter(product__brand__subcetegory__name=subcategory_id)
        
    # 4. Brand
    if brands_selected:
        qs = qs.filter(product__brand__name__in=brands_selected)

    # 5. Size
    if sizes_selected:
        qs = qs.filter(size__id__in=sizes_selected)
    
    # 6. Price
    if min_price:
        try:
            qs = qs.filter(price__gte=float(min_price))
        except ValueError: pass
    if max_price:
        try:
            qs = qs.filter(price__lte=float(max_price))
        except ValueError: pass

    # Context Data for Sidebar
    # Categories (Deduplicate by Name)
    raw_categories = base_qs.order_by().values('product__brand__subcetegory__category__id', 'product__brand__subcetegory__category__name').distinct()
    categories = []
    seen_cat_names = set()
    for c in raw_categories:
        name = (c.get('product__brand__subcetegory__category__name') or '').strip()
        if name and name not in seen_cat_names:
            seen_cat_names.add(name)
            categories.append({'id': c['product__brand__subcetegory__category__id'], 'name': name})

    # Subcategories (Deduplicated by Name)
    sub_qs = base_qs.order_by()
    if category_id:
        sub_qs = sub_qs.filter(product__brand__subcetegory__category_id=category_id)
    raw_subcats = sub_qs.values_list('product__brand__subcetegory__name', flat=True).distinct()
    subcategories = sorted(list(set(s.strip() for s in raw_subcats if s)))

    # Brands (Deduplicated by Name)
    brand_qs = base_qs.order_by()
    if subcategory_id:
        # If user picked a subcategory name, filter brands by that name
        brand_qs = brand_qs.filter(product__brand__subcetegory__name=subcategory_id)
    elif category_id:
        brand_qs = brand_qs.filter(product__brand__subcetegory__category_id=category_id)
    raw_brands = brand_qs.values_list('product__brand__name', flat=True).distinct()
    brands = sorted(list(set(b.strip() for b in raw_brands if b)))

    # Sizes (Conditional Visibility: only if Category or Subcategory is selected)
    # Filter available sizes by the selected Category and Subcategory to show only relevant options
    sizes_list = []
    if category_id or subcategory_id:
        size_qs = base_qs.order_by()
        if category_id:
            size_qs = size_qs.filter(product__brand__subcetegory__category_id=category_id)
        if subcategory_id:
            size_qs = size_qs.filter(product__brand__subcetegory__name=subcategory_id)
            
        available_sizes = list(size_qs.values('size__id', 'size__name').distinct())
        for s in available_sizes:
            if s['size__id']:
                name = (s['size__name'] or '').strip().lower()
                # Do not show "Default" or placeholder sizes
                if name not in ['default', 'none', '', 'standard']:
                    sizes_list.append({'id': s['size__id'], 'name': s['size__name']})

    sales_sub = Subquery(
        OrderItem.objects.filter(variant_id=OuterRef('pk'))
        .values('variant_id')
        .annotate(s=Sum('quantity'))
        .values('s')[:1]
    )
    qs = qs.annotate(sales=sales_sub)
    if sort == 'best':
        qs = qs.order_by(F('sales').desc(nulls_last=True))
    elif sort == 'price_asc':
        qs = qs.order_by('price')
    elif sort == 'price_desc':
        qs = qs.order_by('-price')
    else:
        qs = qs.order_by('-id')

    top_sellers = OrderItem.objects.values('variant_id').annotate(s=Sum('quantity')).order_by('-s')[:12]
    best_ids = {row['variant_id'] for row in top_sellers}

    buyer_id = request.session.get('buyer_id')
    wishlist_ids = set()
    if buyer_id:
        wishlist_ids = set(WishlistItem.objects.filter(buyer_id=buyer_id).values_list('variant_id', flat=True))

    paginator = Paginator(qs, 9)
    page_number = request.GET.get('page', 1)
    page_obj = paginator.get_page(page_number)

    for item in page_obj:
        item.calculated_image_url = _resolve_shop_image_url(item.product, item)
        if item.product.base_price > item.price:
            item.discount_amt = item.product.base_price - item.price
            item.discount_pct = int(round(((item.product.base_price - item.price) / item.product.base_price) * 100))
        else:
            item.discount_amt = 0
            item.discount_pct = 0

    if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
        return render(request, 'partials/by_product_list.html', {
            'page_obj': page_obj,
            'paginator': paginator,
            'total': qs.count(),
            'wishlist_ids': wishlist_ids,
            'best_ids': best_ids
        })

    return render(request, 'by_shop.html', {
        'page_obj': page_obj,
        'paginator': paginator,
        'total': qs.count(),
        'categories': categories,
        'subcategories': subcategories,
        'brands': brands,
        'brands_selected': brands_selected,
        'sizes_list': sizes_list,
        'sizes_selected': sizes_selected,
        'sort': sort,
        'best_ids': best_ids,
        'wishlist_ids': wishlist_ids,
        'selected_category': category_id,
        'selected_subcategory': subcategory_id,
        'q': q,
        'price_min': price_min,
        'price_max': price_max,
        'selected_min_price': min_price or price_min,
        'selected_max_price': max_price or price_max,
    })

@never_cache
def by_shop_api(request):
    unique_variant_ids = ProductVariant.objects.filter(
        product__status=True,
        stock__gt=0
    ).values('product_id').annotate(first_id=Max('id')).values('first_id')

    base_qs = ProductVariant.objects.select_related(
        'product',
        'product__brand',
        'product__brand__subcetegory',
        'product__brand__subcetegory__category'
    ).filter(
        id__in=unique_variant_ids
    )
    category_id = request.GET.get('category')
    if category_id == 'None':
        category_id = None
    q = (request.GET.get('q') or '').strip()

    qs = base_qs
    if category_id:
        qs = qs.filter(product__brand__subcetegory__category_id=category_id)
    if q:
        qs = qs.filter(
            Q(product__name__icontains=q) |
            Q(product__brand__name__icontains=q)
        )

    sales_sub = Subquery(
        OrderItem.objects.filter(variant_id=OuterRef('pk'))
        .values('variant_id')
        .annotate(s=Sum('quantity'))
        .values('s')[:1]
    )
    qs = qs.annotate(sales=sales_sub).order_by('-id')

    top_sellers = OrderItem.objects.values('variant_id').annotate(s=Sum('quantity')).order_by('-s')[:12]
    best_ids = {row['variant_id'] for row in top_sellers}

    buyer_id = request.session.get('buyer_id')
    wishlist_ids = set()
    if buyer_id:
        wishlist_ids = set(WishlistItem.objects.filter(buyer_id=buyer_id).values_list('variant_id', flat=True))

    paginator = Paginator(qs, 9)
    page = int(request.GET.get('page', 1) or 1)
    page_obj = paginator.get_page(page)

    items = []
    for v in page_obj:
        p = v.product
        img = _resolve_shop_image_url(p, v)
        
        # Get all available sizes for this product
        available_sizes = list(
            ProductVariant.objects.filter(
                product=p, 
                stock__gt=0
            ).values_list('size__name', flat=True).distinct().order_by('size__name')
        )
        
        items.append({
            "id": v.id,
            "price": float(v.price),
            "product_name": p.name,
            "brand_name": getattr(p.brand, 'name', ''),
            "image_url": img,
            "is_best": v.id in best_ids,
            "in_wishlist": v.id in wishlist_ids,
            "available_sizes": available_sizes,
        })
    return JsonResponse({
        "items": items,
        "meta": {
            "total": qs.count(),
            "start": page_obj.start_index() if items else 0,
            "end": page_obj.end_index() if items else 0,
            "page": page_obj.number,
            "pages": paginator.num_pages,
            "has_next": page_obj.has_next(),
            "has_prev": page_obj.has_previous(),
        }
    })

@never_cache
def toggle_wishlist_api(request, variant_id):
    buyer_id = request.session.get("buyer_id")
    if not buyer_id:
        return JsonResponse({"status": "error", "message": "Login required"}, status=401)
    
    try:
        buyer = Buyer.objects.get(id=buyer_id)
        variant = ProductVariant.objects.get(id=variant_id, product__status=True)
        
        wish_item = WishlistItem.objects.filter(buyer=buyer, variant=variant).first()
        if wish_item:
            wish_item.delete()
            return JsonResponse({"status": "removed", "in_wishlist": False})
        else:
            WishlistItem.objects.create(buyer=buyer, variant=variant)
            return JsonResponse({"status": "added", "in_wishlist": True})
            
    except (Buyer.DoesNotExist, ProductVariant.DoesNotExist):
        return JsonResponse({"status": "error", "message": "Not found"}, status=404)

@never_cache
def add_to_cart(request, variant_id):
    buyer_id = request.session.get("buyer_id")
    if not buyer_id:
        
        return redirect("by_login")

    try:
        buyer = Buyer.objects.get(id=buyer_id)
    except Buyer.DoesNotExist:
        
        return redirect("by_login")

    # Prioritize variant_id from POST if available for dynamic frontend updates
    post_variant_id = request.POST.get("variant_id")
    effective_variant_id = post_variant_id if post_variant_id else variant_id

    try:
        variant = ProductVariant.objects.get(id=effective_variant_id, product__status=True)
    except (ProductVariant.DoesNotExist, ValueError):
        return redirect("by_shop")

    quantity_to_add = 1
    if request.method == "POST":
        try:
            qty = int(request.POST.get("quantity", "1"))
            if qty > 0:
                quantity_to_add = qty
        except Exception:
            quantity_to_add = 1

    cart_item, created = CartItem.objects.get_or_create(
        buyer=buyer,
        variant=variant,
        defaults={"quantity": 1},
    )

    if created:
        
        cart_item.quantity = min(quantity_to_add, variant.stock if variant.stock else quantity_to_add)
        cart_item.save()
    else:
        
        if cart_item.quantity < variant.stock:
            cart_item.quantity = min(cart_item.quantity + quantity_to_add, variant.stock)
            cart_item.save()
        if request.headers.get("x-requested-with") == "XMLHttpRequest":
            return JsonResponse({"status": "success", "message": "Added to cart", "cart_count": CartItem.objects.filter(buyer=buyer).count()})

    return redirect("by_cart")

@never_cache
def add_to_wishlist(request, variant_id):
    buyer_id = request.session.get("buyer_id")
    if not buyer_id:
        return redirect("by_login")
    try:
        buyer = Buyer.objects.get(id=buyer_id)
    except Buyer.DoesNotExist:
        return redirect("by_login")
    try:
        variant = ProductVariant.objects.get(id=variant_id, product__status=True)
    except ProductVariant.DoesNotExist:
        return redirect("by_shop")
    from .models import WishlistItem
    WishlistItem.objects.get_or_create(buyer=buyer, variant=variant)
    if request.headers.get("x-requested-with") == "XMLHttpRequest":
        return JsonResponse({"status": "success", "message": "Added to wishlist"})
    return redirect("by_wishlist")

@never_cache
@buyer_login_required
def by_wishlist(request):
    buyer_id = request.session.get("buyer_id")
    buyer = Buyer.objects.get(id=buyer_id)
    items = WishlistItem.objects.select_related(
        "variant",
        "variant__product",
        "variant__product__brand"
    ).filter(buyer=buyer).order_by("-added_at")
    return render(request, "by_wishlist.html", {
        "wishlist_items": items,
        "buyer": buyer
    })

@never_cache
@buyer_login_required
def remove_wishlist_item(request, item_id):
    buyer_id = request.session.get("buyer_id")
    WishlistItem.objects.filter(id=item_id, buyer_id=buyer_id).delete()
    if request.headers.get("x-requested-with") == "XMLHttpRequest":
        return JsonResponse({"success": True})
    return redirect("by_wishlist")

@never_cache
@buyer_login_required
def by_cart(request):
    buyer_id = request.session.get("buyer_id")
    buyer = Buyer.objects.get(id=buyer_id)


    if request.method == "POST":
        for item in CartItem.objects.filter(buyer=buyer):
            quantity_key = f"quantity_{item.id}"
            if quantity_key in request.POST:
                try:
                    new_quantity = int(request.POST.get(quantity_key))
                    
                    if new_quantity < 1:
                        new_quantity = 1
                    
                    
                    if new_quantity <= item.variant.stock:
                        item.quantity = new_quantity
                        item.save()
                    else:
                       
                        item.quantity = item.variant.stock
                        item.save()
                        
                except ValueError:
                    
                    item.quantity = 1
                    item.save()
        cart_items = CartItem.objects.select_related(
            "variant",
            "variant__product"
        ).filter(buyer=buyer)
        subtotal = 0
        items_payload = []
        for item in cart_items:
            if item.quantity < 1:
                item.quantity = 1
                item.save()
            item.total_price = item.variant.price * item.quantity
            subtotal += item.total_price
            items_payload.append({
                "id": item.id,
                "quantity": item.quantity,
                "line_total": float(item.total_price),
            })
        if request.headers.get("x-requested-with") == "XMLHttpRequest":
            return JsonResponse({
                "subtotal": float(subtotal),
                "total": float(subtotal),
                "items": items_payload
            })
        return redirect("by_cart")

    cart_items = CartItem.objects.select_related(
        "variant",
        "variant__product",
        "variant__color",
        "variant__size"
    ).filter(buyer=buyer)

    subtotal = 0
    for item in cart_items:
        if item.quantity < 1:
            item.quantity = 1
            item.save()
        item.total_price = item.variant.price * item.quantity
        subtotal += item.total_price
        # Resolve image URL for each item using the centralized helper
        item.image_url = _resolve_shop_image_url(item.variant.product, item.variant) or 'https://images.unsplash.com/photo-1539109136881-3be0616acf4b?auto=format&fit=crop&q=80&w=200'

    context = {
        "cart_items": cart_items,
        "subtotal": subtotal,
        "total": subtotal,  
    }

    return render(request, "by_cart.html", context)

@never_cache
@buyer_login_required
def by_apply_coupon(request):
    if request.method == "POST":
        from admin_panel.models import Coupon
        code = request.POST.get("coupon_code", "").strip().upper()
        buyer_id = request.session.get("buyer_id")
        buyer = Buyer.objects.get(id=buyer_id)
        
        cart_items = CartItem.objects.filter(buyer=buyer)
        subtotal = sum(item.variant.price * item.quantity for item in cart_items)
        
        try:
            coupon = Coupon.objects.get(code=code, status=True)
            today = timezone.now().date()
            
            if not (coupon.start_date <= today <= coupon.end_date):
                return JsonResponse({"success": False, "message": "Coupon has expired"})
            
            if coupon.times_used >= coupon.usage_limit:
                return JsonResponse({"success": False, "message": "Coupon usage limit reached"})
            
            if subtotal < coupon.min_order_amount:
                return JsonResponse({"success": False, "message": f"Minimum order amount of ₹{coupon.min_order_amount} required"})
            
            # Calculate discount
            if coupon.discount_type == 'percentage':
                discount = (subtotal * coupon.discount_value) / 100
            else:
                discount = coupon.discount_value
                
            discount = min(discount, subtotal) # Cannot exceed total
            
            request.session['applied_coupon_code'] = coupon.code
            
            return JsonResponse({
                "success": True, 
                "message": "Coupon applied successfully",
                "discount": float(discount),
                "total": float(subtotal - discount)
            })
            
        except Coupon.DoesNotExist:
            return JsonResponse({"success": False, "message": "Invalid coupon code"})
            
    return JsonResponse({"success": False, "message": "Invalid request"})

@never_cache
@buyer_login_required
def by_remove_coupon(request):
    if 'applied_coupon_code' in request.session:
        del request.session['applied_coupon_code']
    return JsonResponse({"success": True})

@never_cache
@buyer_login_required
def remove_from_cart(request, item_id):
    buyer_id = request.session.get("buyer_id")
    CartItem.objects.filter(id=item_id, buyer_id=buyer_id).delete()
    return redirect("by_cart")

@never_cache
@buyer_login_required
def by_checkout(request):
    buyer_id = request.session.get("buyer_id")
    buyer = Buyer.objects.get(id=buyer_id)
    
    cart_items = CartItem.objects.select_related(
        "variant",
        "variant__product"
    ).filter(buyer=buyer)
    
    if not cart_items.exists():
        
        return redirect("by_cart")
    
    subtotal = 0
    for item in cart_items:
        if item.quantity < 1:
            item.quantity = 1
            item.save()
        item.total_price = float(item.variant.price) * item.quantity
        subtotal += item.total_price
        # Resolve image URL for each item
        item.image_url = _resolve_shop_image_url(item.variant.product, item.variant) or 'https://images.unsplash.com/photo-1591336395442-99569fa40317?q=80&w=1887&auto=format&fit=crop'
    
    # Handle discount logic
    discount_amount = 0
    applied_coupon = None
    coupon_code = request.session.get('applied_coupon_code')
    if coupon_code:
        from admin_panel.models import Coupon
        try:
            coupon = Coupon.objects.get(code=coupon_code, status=True)
            today = timezone.now().date()
            if coupon.start_date <= today <= coupon.end_date and subtotal >= coupon.min_order_amount and coupon.times_used < coupon.usage_limit:
                if coupon.discount_type == 'percentage':
                    discount_amount = (Decimal(subtotal) * coupon.discount_value) / 100
                else:
                    discount_amount = coupon.discount_value
                discount_amount = min(discount_amount, Decimal(subtotal))
                applied_coupon = coupon
            else:
                # Coupon no longer valid, remove from session
                del request.session['applied_coupon_code']
        except Coupon.DoesNotExist:
            del request.session['applied_coupon_code']

    total = Decimal(subtotal) - Decimal(discount_amount)
    
    saved_addresses = Address.objects.filter(buyer=buyer).order_by('-is_default', '-created_at')
    
    # If no saved addresses exist, but profile has address info, create one automatically
    if not saved_addresses.exists() and buyer.address and buyer.city and buyer.state:
        # Split names if possible
        names = buyer.name.split(' ', 1)
        fname = names[0]
        lname = names[1] if len(names) > 1 else ""
        
        Address.objects.create(
            buyer=buyer,
            first_name=fname,
            last_name=lname,
            email=buyer.email,
            phone=buyer.phone or "",
            address=buyer.address,
            city=buyer.city,
            state=buyer.state,
            postal_code=buyer.pincode or "",
            country="India", # Default
            address_type='home',
            is_default=True
        )
        saved_addresses = Address.objects.filter(buyer=buyer)
    
    context = {
        "cart_items": cart_items,
        "subtotal": subtotal,
        "discount_amount": float(discount_amount),
        "total": float(total),
        "applied_coupon": applied_coupon,
        "buyer": buyer,
        "saved_addresses": saved_addresses,
    }
    
    return render(request, 'by_checkout.html', context)

def generate_order_number():
    """Generate unique order number"""
    timestamp = timezone.now().strftime('%Y%m%d%H%M%S')
    random_str = ''.join(random.choices(string.ascii_uppercase + string.digits, k=6))
    return f"ORD-{timestamp}-{random_str}"

@never_cache
@buyer_login_required
def place_order(request):
    if request.method != "POST":
        return redirect("by_checkout")
    
    buyer_id = request.session.get("buyer_id")
    buyer = Buyer.objects.get(id=buyer_id)
    cart_items = CartItem.objects.select_related("variant", "variant__product").filter(buyer=buyer)
    if not cart_items.exists():
        return redirect("by_cart")
    for item in cart_items:
        if item.quantity > item.variant.stock:
            return redirect("by_checkout")
    address_id = request.POST.get("address_id")
    delivery_time_slot = request.POST.get("delivery_time_slot")
    
    if address_id and address_id != "new":
        try:
            addr = Address.objects.get(id=address_id, buyer=buyer)
            first_name = addr.first_name
            last_name = addr.last_name
            email = addr.email
            phone = addr.phone
            address = addr.address
            address_line2 = addr.address_line2
            state_city = f"{addr.city}, {addr.state}"
            city = addr.city
            state = addr.state
            postal_code = addr.postal_code
            country = addr.country
            company_name = None
        except Address.DoesNotExist:
            return redirect("by_checkout")
    else:
        first_name = request.POST.get("c_fname", "").strip()
        last_name = request.POST.get("c_lname", "").strip()
        company_name = request.POST.get("c_companyname", "").strip()
        email = request.POST.get("c_email_address", "").strip()
        phone = request.POST.get("c_phone", "").strip()
        address = request.POST.get("c_address", "").strip()
        address_line2 = request.POST.get("c_address_line2", "").strip()
        city = request.POST.get("c_city", "").strip()
        state = request.POST.get("c_state", "").strip()
        state_city = f"{city}, {state}"
        postal_code = request.POST.get("c_postal_zip", "").strip()
        country = request.POST.get("c_country", "India").strip() or "India"
        
        save_address = request.POST.get("save_address") == "on"
        address_type = request.POST.get("address_type", "home")
        
        if not all([first_name, last_name, email, phone, address, city, state, postal_code, country]):
            return redirect("by_checkout")
            
        if save_address:
            Address.objects.create(
                buyer=buyer,
                first_name=first_name,
                last_name=last_name,
                email=email,
                phone=phone,
                address=address,
                address_line2=address_line2,
                city=city,
                state=state,
                postal_code=postal_code,
                country=country,
                address_type=address_type
            )
        elif not Address.objects.filter(buyer=buyer).exists():
            # If no addresses exist, save this first one as default anyway (per user request)
            Address.objects.create(
                buyer=buyer,
                first_name=first_name,
                last_name=last_name,
                email=email,
                phone=phone,
                address=address,
                address_line2=address_line2,
                city=city,
                state=state,
                postal_code=postal_code,
                country=country,
                address_type=address_type,
                is_default=True
            )

    payment_method = request.POST.get("payment_method", "cash_on_delivery")
    order_notes = request.POST.get("c_order_notes", "").strip()
    ship_to_different = request.POST.get("c_ship_different_address") == "1"
    
    subtotal = sum(item.variant.price * item.quantity for item in cart_items)
    
    # Handle discount logic for order placement
    discount_amount = 0
    applied_coupon = None
    coupon_code = request.session.get('applied_coupon_code')
    if coupon_code:
        from admin_panel.models import Coupon
        try:
            coupon = Coupon.objects.get(code=coupon_code, status=True)
            today = timezone.now().date()
            if coupon.start_date <= today <= coupon.end_date and subtotal >= coupon.min_order_amount and coupon.times_used < coupon.usage_limit:
                if coupon.discount_type == 'percentage':
                    discount_amount = (Decimal(subtotal) * coupon.discount_value) / 100
                else:
                    discount_amount = coupon.discount_value
                discount_amount = min(discount_amount, Decimal(subtotal))
                applied_coupon = coupon
        except Coupon.DoesNotExist:
            pass

    total = Decimal(subtotal) - Decimal(discount_amount)
    try:
        with transaction.atomic():
            order_number = generate_order_number()
            order = Order.objects.create(
                buyer=buyer,
                order_number=order_number,
                first_name=first_name,
                last_name=last_name,
                company_name=company_name,
                email=email,
                phone=phone,
                address=address,
                address_line2=address_line2 if address_line2 else None,
                city=city,
                state=state,
                postal_code=postal_code,
                country=country,
                ship_to_different_address=ship_to_different,
                subtotal=subtotal,
                coupon=applied_coupon,
                discount_amount=discount_amount,
                total=total,
                payment_method=payment_method,
                order_notes=order_notes if order_notes else None,
                delivery_time_slot=delivery_time_slot,
            )
            # Clear coupon from session after placing order
            if 'applied_coupon_code' in request.session:
                del request.session['applied_coupon_code']
            
            if applied_coupon:
                applied_coupon.times_used = F('times_used') + 1
                applied_coupon.save()
            if ship_to_different:
                shipping_first_name = request.POST.get("c_diff_fname", "").strip()
                shipping_last_name = request.POST.get("c_diff_lname", "").strip()
                shipping_company_name = request.POST.get("c_diff_companyname", "").strip()
                shipping_address = request.POST.get("c_diff_address", "").strip()
                shipping_address_line2 = request.POST.get("c_diff_address_line2", "").strip()
                shipping_state_city = request.POST.get("c_diff_state_country", "").strip()
                shipping_postal_code = request.POST.get("c_diff_postal_zip", "").strip()
                shipping_country = request.POST.get("c_diff_country", "").strip()
                if all([shipping_first_name, shipping_last_name, shipping_address, shipping_state_city, shipping_postal_code, shipping_country]):
                    order.shipping_first_name = shipping_first_name
                    order.shipping_last_name = shipping_last_name
                    order.shipping_company_name = shipping_company_name if shipping_company_name else None
                    order.shipping_address = shipping_address
                    order.shipping_address_line2 = shipping_address_line2 if shipping_address_line2 else None
                    order.shipping_city = shipping_state_city
                    order.shipping_state = shipping_state_city
                    order.shipping_postal_code = shipping_postal_code
                    order.shipping_country = shipping_country
                    order.save()
            for item in cart_items:
                OrderItem.objects.create(
                    order=order,
                    variant=item.variant,
                    product_name=item.variant.product.name,
                    quantity=item.quantity,
                    price=item.variant.price,
                    total=item.variant.price * item.quantity
                )
                updated = ProductVariant.objects.filter(id=item.variant_id, stock__gte=item.quantity).update(stock=F('stock') - item.quantity)
                if not updated:
                    raise ValueError("Insufficient stock")
            cart_items.delete()
            
            # If payment method is UPI, create Razorpay order
            if payment_method == "upi":
                try:
                    client = razorpay.Client(auth=(settings.RAZORPAY_KEY_ID, settings.RAZORPAY_KEY_SECRET))
                    data = {
                        "amount": int(total * 100),  # amount in paise
                        "currency": "INR",
                        "receipt": order.order_number,
                    }
                    razorpay_order = client.order.create(data=data)
                    order.razorpay_order_id = razorpay_order['id']
                    order.save()
                    
                    return JsonResponse({
                        "success": True,
                        "payment_method": "upi",
                        "razorpay_order_id": razorpay_order['id'],
                        "razorpay_key": settings.RAZORPAY_KEY_ID,
                        "amount": float(total),
                        "order_id": order.id,
                        "currency": "INR",
                        "name": f"{first_name} {last_name}",
                        "email": email,
                        "phone": phone
                    })
                except Exception as e:
                    # This will trigger the rollback for the whole atomic transaction
                    raise ValueError(f"Razorpay order creation failed: {str(e)}")

            if payment_method == "cash_on_delivery":
                layer = get_channel_layer()
                if layer:
                    payload = {
                        "id": order.id,
                        "order_number": order.order_number,
                        "buyer_id": buyer.id,
                        "buyer_name": buyer.name,
                        "email": order.email,
                        "total": float(order.total),
                        "created_at": order.created_at.strftime("%Y-%m-%d %H:%M"),
                        "status": order.status,
                        "total_items": sum(i.quantity for i in order.items.all()),
                    }   
                    async_to_sync(layer.group_send)("orders", {
                        "type": "order_added",
                        "order": payload,
                    })
    except Exception as e:
        if request.headers.get("x-requested-with") == "XMLHttpRequest":
            return JsonResponse({"success": False, "error": str(e)})
        return redirect("by_checkout")
    
    if request.headers.get("x-requested-with") == "XMLHttpRequest":
        return JsonResponse({"success": True, "payment_method": "cash_on_delivery"})
    
    return redirect("by_history")

@never_cache
@buyer_login_required
def verify_payment(request):
    if request.method != "POST":
        return JsonResponse({"success": False, "error": "Method not allowed"}, status=405)
    
    import json
    try:
        data = json.loads(request.body)
        razorpay_payment_id = data.get('razorpay_payment_id')
        razorpay_order_id = data.get('razorpay_order_id')
        razorpay_signature = data.get('razorpay_signature')
        order_id = data.get('orderId')
        
        client = razorpay.Client(auth=(settings.RAZORPAY_KEY_ID, settings.RAZORPAY_KEY_SECRET))
        
        params_dict = {
            'razorpay_order_id': razorpay_order_id,
            'razorpay_payment_id': razorpay_payment_id,
            'razorpay_signature': razorpay_signature
        }
        
        # Verify the signature
        client.utility.verify_payment_signature(params_dict)
        
        # If verification is successful, update the order
        order = Order.objects.get(id=order_id)
        order.razorpay_payment_id = razorpay_payment_id
        order.razorpay_signature = razorpay_signature
        order.payment_status = 'paid'
        order.save()
        
        # Notify admin via channels
        layer = get_channel_layer()
        if layer:
            payload = {
                "id": order.id,
                "order_number": order.order_number,
                "buyer_id": order.buyer_id,
                "buyer_name": order.buyer.name,
                "email": order.email,
                "total": float(order.total),
                "created_at": order.created_at.strftime("%Y-%m-%d %H:%M"),
                "status": order.status,
                "total_items": sum(i.quantity for i in order.items.all()),
            }
            async_to_sync(layer.group_send)("orders", {
                "type": "order_added",
                "order": payload,
            })
            
        return JsonResponse({"success": True})
        
    except razorpay.errors.SignatureVerificationError:
        return JsonResponse({"success": False, "error": "Invalid signature"}, status=400)
    except Exception as e:
        return JsonResponse({"success": False, "error": str(e)}, status=400)

@never_cache
@buyer_login_required
def cancel_unpaid_order(request):
    if request.method != "POST":
        return JsonResponse({"success": False, "error": "Method not allowed"}, status=405)
    
    import json
    try:
        data = json.loads(request.body)
        order_id = data.get('orderId')
        order = Order.objects.get(id=order_id, payment_status='pending')
        
        # Return items to stock
        for item in order.items.all():
            ProductVariant.objects.filter(id=item.variant_id).update(stock=F('stock') + item.quantity)
        
        order.status = 'cancelled'
        order.save()
        
        return JsonResponse({"success": True})
    except Exception as e:
        return JsonResponse({"success": False, "error": str(e)}, status=400)

@never_cache
@buyer_login_required
def delete_address(request, address_id):
    if request.method != "POST":
        return JsonResponse({"success": False, "message": "Invalid method"}, status=405)
    
    buyer_id = request.session.get("buyer_id")
    try:
        address = Address.objects.get(id=address_id, buyer_id=buyer_id)
        was_default = address.is_default
        address.delete()
        if was_default:
            new_default = Address.objects.filter(buyer_id=buyer_id).first()
            if new_default:
                new_default.is_default = True
                new_default.save()
        return JsonResponse({"success": True})
    except Address.DoesNotExist:
        return JsonResponse({"success": False, "message": "Address not found"}, status=404)

@never_cache
@buyer_login_required
def by_history(request):
    buyer_id = request.session.get("buyer_id")
    buyer = Buyer.objects.get(id=buyer_id)
    
    orders = Order.objects.filter(
        buyer=buyer
    ).filter(
        Q(payment_method='cash_on_delivery') | Q(payment_status='paid')
    ).prefetch_related(
        "items",
        "items__variant",
        "items__variant__product"
    ).order_by("-created_at")
    
    for order in orders:
        for it in order.items.all():
            if it.variant:
                it.image_url = _resolve_shop_image_url(it.variant.product, it.variant) or 'https://images.unsplash.com/photo-1539109136881-3be0616acf4b?auto=format&fit=crop&q=80&w=100'
            else:
                it.image_url = 'https://images.unsplash.com/photo-1539109136881-3be0616acf4b?auto=format&fit=crop&q=80&w=100'

    status_counts = {
        "all": orders.count(),
        "confirmed": orders.filter(status="confirmed").count(),
        "processing": orders.filter(status="processing").count(),
        "shipped": orders.filter(status="shipped").count(),
        "delivered": orders.filter(status="delivered").count(),
        "cancelled": orders.filter(status="cancelled").count(),
    }
    return render(request, 'by_history.html', {
        "orders": orders,
        "status_counts": status_counts,
        "buyer": buyer
    })

@never_cache
@buyer_login_required

@never_cache
@buyer_login_required
def by_cancel_order(request, order_id):
    if request.method != "POST":
        return redirect("by_history")
    buyer_id = request.session.get("buyer_id")
    try:
        order = Order.objects.select_related("buyer").prefetch_related(
            "items",
            "items__variant"
        ).get(id=order_id, buyer_id=buyer_id)
    except Order.DoesNotExist:
        
        return redirect("by_history")
    if order.status not in ("confirmed", "processing"):
        return redirect("by_history")
    
    reason = request.POST.get('reason', 'No reason provided')
    for item in order.items.all():
        ProductVariant.objects.filter(id=item.variant_id).update(stock=F('stock') + item.quantity)
    order.status = "cancelled"
    order.cancellation_reason = reason
    order.save()
    layer = get_channel_layer()
    if layer:
        payload = {
            "id": order.id,
            "order_number": order.order_number,
            "buyer_id": order.buyer_id,
            "buyer_name": order.buyer.name,
            "email": order.email,
            "total": float(order.total),
            "created_at": order.created_at.strftime("%Y-%m-%d %H:%M"),
            "status": order.status,
            "cancellation_reason": order.cancellation_reason,
            "total_items": sum(i.quantity for i in order.items.all()),
        }
        async_to_sync(layer.group_send)("orders", {
            "type": "order_updated",
            "order": payload,
        })
    messages.success(request, "Your order has been cancelled.")
    return redirect("by_history")

@never_cache
@buyer_login_required
def by_return_order(request, order_id):
    if request.method != "POST":
        return redirect("by_history")
    buyer_id = request.session.get("buyer_id")
    try:
        order = Order.objects.select_related("buyer").prefetch_related(
            "items",
            "items__variant"
        ).get(id=order_id, buyer_id=buyer_id)
    except Order.DoesNotExist:
        return redirect("by_history")
    if order.status != "delivered":
        return redirect("by_history")
    order.status = "return_requested"
    order.save()
    layer = get_channel_layer()
    if layer:
        payload = {
            "id": order.id,
            "order_number": order.order_number,
            "buyer_id": order.buyer_id,
            "buyer_name": order.buyer.name,
            "email": order.email,
            "total": float(order.total),
            "created_at": order.created_at.strftime("%Y-%m-%d %H:%M"),
            "status": order.status,
            "total_items": sum(i.quantity for i in order.items.all()),
        }
        async_to_sync(layer.group_send)("orders", {
            "type": "order_updated",
            "order": payload,
        })
    messages.success(request, "Return request submitted. Supplier will verify shortly.")
    return redirect("by_history")

@never_cache
@buyer_login_required
def by_order_items_api(request, order_id):
    buyer_id = request.session.get("buyer_id")
    try:
        order = Order.objects.select_related("buyer").prefetch_related(
            "items",
            "items__variant",
            "items__variant__product",
            "items__variant__color",
            "items__variant__size",
        ).get(id=order_id, buyer_id=buyer_id)
    except Order.DoesNotExist:
        return JsonResponse({"items": []})
    items = []
    for it in order.items.all():
        img = _resolve_shop_image_url(it.variant.product, it.variant)
        items.append({
            "product_name": it.product_name,
            "quantity": it.quantity,
            "price": float(it.price),
            "total": float(it.total),
            "image_url": img,
            "color": getattr(getattr(it.variant, "color", None), "name", ""),
            "size": getattr(getattr(it.variant, "size", None), "name", ""),
        })
    return JsonResponse({"items": items})

def by_logout(request):
    request.session.pop("buyer_id", None)
    request.session.pop("buyer_name", None)
    request.session.pop("buyer_email", None)
    messages.success(request, "Logged out successfully.", extra_tags="buyer")
    return redirect('by_index')

@never_cache
@buyer_login_required
def by_profile(request):
    buyer_id = request.session.get("buyer_id")
    try:
        buyer = Buyer.objects.get(id=buyer_id)
    except Buyer.DoesNotExist:
        return redirect("by_login")
    return render(request, "by_profile.html", {"buyer": buyer})

@never_cache
@buyer_login_required
def by_update_profile(request):
    if request.method != "POST":
        return redirect("by_profile")
    buyer_id = request.session.get("buyer_id")
    try:
        buyer = Buyer.objects.get(id=buyer_id)
    except Buyer.DoesNotExist:
        return redirect("by_login")
    
    # name and email are not changable
    gender = request.POST.get("gender", "").strip()
    phone = request.POST.get("phone", "").strip()
    address = request.POST.get("address", "").strip()
    city = request.POST.get("city", "").strip()
    state = request.POST.get("state", "").strip()
    pincode = request.POST.get("pincode", "").strip()
    profile_image = request.FILES.get("profile_image")
    
    if gender:
        buyer.gender = gender
    if phone:
        buyer.phone = phone
    if address:
        buyer.address = address
    if city:
        buyer.city = city
    if state:
        buyer.state = state
    if pincode:
        buyer.pincode = pincode
    if profile_image:
        buyer.profile_image = profile_image
        
    new_password = request.POST.get("new_password", "").strip()
    confirm_password = request.POST.get("confirm_password", "").strip()
    if new_password and confirm_password:
        if new_password == confirm_password:
            buyer.password = make_password(new_password)
            messages.success(request, "Password changed successfully.", extra_tags="buyer")
        else:
            messages.error(request, "Passwords do not match.", extra_tags="buyer")

    buyer.save()
    if not new_password:
        messages.success(request, "Profile updated successfully.", extra_tags="buyer")
    return redirect("by_profile")

@never_cache
@buyer_login_required
def by_order_receipt(request, order_id):
    buyer_id = request.session.get("buyer_id")
    try:
        order = Order.objects.select_related("buyer").prefetch_related(
            "items",
            "items__variant",
            "items__variant__product",
            "items__variant__color",
            "items__variant__size",
        ).get(id=order_id, buyer_id=buyer_id)
    except Order.DoesNotExist:
        return redirect("by_history")
    
    for item in order.items.all():
        if item.variant:
            item.image_url = _resolve_shop_image_url(item.variant.product, item.variant) or 'https://images.unsplash.com/photo-1591336395442-99569fa40317?q=80&w=1887&auto=format&fit=crop'
        else:
            item.image_url = 'https://images.unsplash.com/photo-1591336395442-99569fa40317?q=80&w=1887&auto=format&fit=crop'

    return render(request, "by_receipt.html", {"order": order})

