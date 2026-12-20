from fastapi import Request


async def get_session(request: Request):
    factory = request.app.state.session_factory
    async with factory() as session:
        yield session


def get_binding_service(request: Request):
    return request.app.state.binding_service
