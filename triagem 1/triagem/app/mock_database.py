# Mock Database - Test accounts for development/testing
# This provides fallback data when the real database is unavailable

class MockDatabase:
    """Simulated database for testing without real database connection"""
    
    def __init__(self):
        # Default test accounts
        self.usuarios = {
            'admin': 'admin123',
            'teste': 'teste123',
            'user@test.com': 'senha123',
        }
        self.usuario_details = {
            'admin': {'id': 1, 'usuario': 'admin', 'senha': 'admin123'},
            'teste': {'id': 2, 'usuario': 'teste', 'senha': 'teste123'},
            'user@test.com': {'id': 3, 'usuario': 'user@test.com', 'senha': 'senha123'},
        }
    
    def authenticate(self, usuario, senha):
        """Verify credentials"""
        return self.usuarios.get(usuario) == senha
    
    def user_exists(self, usuario):
        """Check if user exists"""
        return usuario in self.usuarios
    
    def get_user(self, usuario):
        """Get user details"""
        return self.usuario_details.get(usuario)
    
    def create_user(self, usuario, senha):
        """Create new user"""
        if usuario in self.usuarios:
            return False  # User already exists
        
        new_id = max([u['id'] for u in self.usuario_details.values()]) + 1
        self.usuarios[usuario] = senha
        self.usuario_details[usuario] = {
            'id': new_id,
            'usuario': usuario,
            'senha': senha
        }
        return True
    
    def update_password(self, usuario, nova_senha):
        """Update user password"""
        if usuario not in self.usuarios:
            return False
        
        self.usuarios[usuario] = nova_senha
        self.usuario_details[usuario]['senha'] = nova_senha
        return True


# Global instance
mock_db = MockDatabase()


def get_mock_database():
    """Get the mock database instance"""
    return mock_db
