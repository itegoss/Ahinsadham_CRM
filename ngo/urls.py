from django.contrib import admin
from django.urls import path, include
from django.conf import settings
from django.conf.urls.static import static

urlpatterns = [
    path('admin/', admin.site.urls),

    path('auth/', include('social_django.urls', namespace='social')),

    path('', include('heart_charity.urls')),  
]

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root = settings.MEDIA_ROOT)
    urlpatterns += static(settings.STATIC_URL, document_root = settings.STATIC_URL)

handler400 = "heart_charity.error_handlers.custom_bad_request"
handler403 = "heart_charity.error_handlers.custom_permission_denied"
handler404 = "heart_charity.error_handlers.custom_page_not_found"
handler500 = "heart_charity.error_handlers.custom_server_error"
