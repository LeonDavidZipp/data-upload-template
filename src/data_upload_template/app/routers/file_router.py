from fastapi import APIRouter

file_router = APIRouter()


@file_router.post("/")
def upload_files(): ...
