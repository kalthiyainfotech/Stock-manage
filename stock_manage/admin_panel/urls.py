from django.urls import path
from admin_panel.views import *

urlpatterns = [
    path('',auth_login,name='auth_login'),
    path('auth_dashboard/',auth_dashboard,name='auth_dashboard'),
    path('profile/', auth_profile, name='auth_profile'),
    path('auth_logout/',auth_logout,name='auth_logout'),
    path('auth_suppliers/',auth_suppliers,name='auth_suppliers'),
    path('add-supplier/', add_supplier, name='add_supplier'),
    path('api/check-supplier-email/', check_supplier_email, name='check_supplier_email'),
    path('supplier/edit/<int:id>/', edit_supplier, name='edit_supplier'),
    path('supplier/delete/<int:id>/', delete_supplier, name='delete_supplier'),
    path('auth_categories/', auth_categories, name='auth_categories'),
    path('add-category/', add_category, name='add_category'),
    path('category/edit/<int:id>/', edit_category, name='edit_category'),
    path('category/delete/<int:id>/', delete_category, name='delete_category'),

    path('auth_subcategories/', auth_subcategories, name='auth_subcategories'),
    path('add-subcategory/', add_subcategory, name='add_subcategory'),
    path('subcategory/edit/<int:id>/', edit_subcategory, name='edit_subcategory'),
    path('subcategory/delete/<int:id>/', delete_subcategory, name='delete_subcategory'),

    path('auth_brands/', auth_brands, name='auth_brands'),
    path('add-brand/', add_brand, name='add_brand'),
    path('brand/edit/<int:id>/', edit_brand, name='edit_brand'),
    path('brand/delete/<int:id>/', delete_brand, name='delete_brand'),


    path('auth_workers/',auth_workers,name='auth_workers'),
    path('add-worker/', add_worker, name='add_worker'),
    path('worker/edit/<int:id>/', edit_worker, name='edit_worker'),
    path('worker/delete/<int:id>/', delete_worker, name='delete_worker'),

    path('auth_holiday/',auth_holiday,name='auth_holiday'),
    path('add-holiday/', add_holiday, name='add_holiday'),
    path('holiday/edit/<int:id>/', edit_holiday, name='edit_holiday'),
    path('holiday/delete/<int:id>/', delete_holiday, name='delete_holiday'),

    path('auth_inventory/',auth_inventory,name='auth_inventory'),
    path('add_inventory/',add_inventory,name='add_inventory'),
    path('edit/inventory/<int:id>/',edit_inventory,name='edit_inventory'),
    path('view/inventory/<int:id>/',view_inventory,name='view_inventory'),
    path('delete/inventory/<int:id>/',delete_inventory,name='delete_inventory'),
    path('delete/inventory/product/<int:product_id>/', delete_product_inventory, name='delete_product_inventory'),

    path('auth_leaves/', auth_leaves, name='auth_leaves'),
    path('leave/approve/<int:id>/', approve_leave, name='approve_leave'),
    path('leave/reject/<int:id>/', reject_leave, name='reject_leave'),
    path('leave/edit/<int:id>/', edit_leave_admin, name='edit_leave_admin'),
    path('leave/delete/<int:id>/', delete_leave_admin, name='delete_leave_admin'),

    path('auth_work_salary/', auth_work_salary, name='auth_work_salary'),
    path('worker_salary_history/<int:id>/', worker_salary_history, name='worker_salary_history'),

    path('auth_buyers/',auth_buyers,name='auth_buyers'),
    path('delete/buyer/<int:id>/',delete_buyer,name='delete_buyer'),

    path('api/get-subcategories/', get_subcategories, name='get_subcategories'),
    path('api/get-brands/', get_brands, name='get_brands'),
    path('api/get-products/', get_products, name='get_products'),

    path('blogs/', auth_blogs, name='auth_blogs'),
    path('blogs/add/', add_blogs, name='add_blogs'),
    path('blogs/edit/<int:id>/', edit_blogs, name='edit_blogs'),
    path('blogs/delete/<int:id>/', delete_blogs, name='delete_blogs'),

    path('contacts/', auth_contacts, name='auth_contacts'),
    path('contacts/delete/<int:id>/', delete_contact, name='delete_contact'),

    path('orders/',auth_order,name='auth_order'),
    path('orders/delete/<int:id>/', delete_order, name='delete_order'),
    path('orders/items/<int:order_id>/', admin_order_items_api, name='admin_order_items_api'),

    path('sliders/', auth_sliders, name='auth_sliders'),
    path('sliders/add/', add_slider, name='add_slider'),
    path('sliders/edit/<int:id>/', edit_slider, name='edit_slider'),
    path('sliders/delete/<int:id>/', delete_slider, name='delete_slider'),
    path('sliders/toggle/<int:id>/', toggle_slider_status, name='toggle_slider_status'),
    path('auth_coupons/', auth_coupons, name='auth_coupons'),
    path('add-coupon/', add_coupon, name='add_coupon'),
    path('coupon/edit/<int:id>/', edit_coupon, name='edit_coupon'),
    path('coupon/delete/<int:id>/', delete_coupon, name='delete_coupon'),
]