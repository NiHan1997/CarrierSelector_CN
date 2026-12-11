"""Display-only ProductType mapping; never used for hardware compatibility decisions."""
from pathlib import Path

MODELS = {
    'iPhone13,1': 'iPhone 12 mini', 'iPhone13,2': 'iPhone 12',
    'iPhone13,3': 'iPhone 12 Pro', 'iPhone13,4': 'iPhone 12 Pro Max',
    'iPhone14,4': 'iPhone 13 mini', 'iPhone14,5': 'iPhone 13',
    'iPhone14,2': 'iPhone 13 Pro', 'iPhone14,3': 'iPhone 13 Pro Max',
    'iPhone14,6': 'iPhone SE (3rd generation)',
    'iPhone14,7': 'iPhone 14', 'iPhone14,8': 'iPhone 14 Plus',
    'iPhone15,2': 'iPhone 14 Pro', 'iPhone15,3': 'iPhone 14 Pro Max',
    'iPhone15,4': 'iPhone 15', 'iPhone15,5': 'iPhone 15 Plus',
    'iPhone16,1': 'iPhone 15 Pro', 'iPhone16,2': 'iPhone 15 Pro Max',
    'iPhone17,3': 'iPhone 16', 'iPhone17,4': 'iPhone 16 Plus',
    'iPhone17,1': 'iPhone 16 Pro', 'iPhone17,2': 'iPhone 16 Pro Max',
    'iPhone17,5': 'iPhone 16e', 'iPhone18,1': 'iPhone 17 Pro',
    'iPhone18,2': 'iPhone 17 Pro Max', 'iPhone18,3': 'iPhone 17',
    'iPhone18,4': 'iPhone Air', 'iPhone18,5': 'iPhone 17e',
    'iPhone19,2': 'iPhone 18 Pro', 'iPhone19,3': 'iPhone 18 Pro Max',
    'iPhone19,7': 'iPhone 18 Pro Max', 'iPhone19,4': 'iPhone Duo',
}

def model_name(product):
    return MODELS.get(product, product or 'iPhone')

def image_path(root, product):
    # Membership check before constructing any path from a device identifier.
    if product not in MODELS:
        return None
    path = Path(root) / 'assets' / 'devices' / (product.replace(',', '_') + '.png')
    return path if path.is_file() else None
