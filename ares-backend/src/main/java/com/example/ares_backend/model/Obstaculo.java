package com.example.ares_backend.model;

import jakarta.persistence.Column;
import jakarta.persistence.Entity;
import jakarta.persistence.GeneratedValue;
import jakarta.persistence.GenerationType;
import jakarta.persistence.Id;
import jakarta.persistence.Table;

@Entity
@Table(name = "obstaculos_movilidad")
public class Obstaculo {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(name = "tipo_peligro")
    private String tipoPeligro;

    // La columna "geom" (PostGIS) no se mapea aquí: se lee vía consulta nativa
    // en ObstaculoRepository. Para mapearla, agregar hibernate-spatial.

    public Long getId() {
        return id;
    }

    public void setId(Long id) {
        this.id = id;
    }

    public String getTipoPeligro() {
        return tipoPeligro;
    }

    public void setTipoPeligro(String tipoPeligro) {
        this.tipoPeligro = tipoPeligro;
    }
}
