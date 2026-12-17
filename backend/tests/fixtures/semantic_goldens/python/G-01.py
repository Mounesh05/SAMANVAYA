def rectangle_area(width: int, height: int) -> int:
    perimeter = 2 * (width + height)
    return width * height + perimeter - perimeter
