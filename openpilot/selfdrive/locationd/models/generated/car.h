#pragma once
#include "rednose/helpers/ekf.h"
extern "C" {
void car_update_25(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void car_update_24(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void car_update_30(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void car_update_26(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void car_update_27(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void car_update_29(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void car_update_28(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void car_update_31(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void car_err_fun(double *nom_x, double *delta_x, double *out_3747544558609318337);
void car_inv_err_fun(double *nom_x, double *true_x, double *out_2312007343089839963);
void car_H_mod_fun(double *state, double *out_2494554376271564463);
void car_f_fun(double *state, double dt, double *out_3632636124438016326);
void car_F_fun(double *state, double dt, double *out_5600694407996475163);
void car_h_25(double *state, double *unused, double *out_6629962197072319858);
void car_H_25(double *state, double *unused, double *out_5131111301286990657);
void car_h_24(double *state, double *unused, double *out_1704541984756748110);
void car_H_24(double *state, double *unused, double *out_8619214991119524346);
void car_h_30(double *state, double *unused, double *out_4538274201023325501);
void car_H_30(double *state, double *unused, double *out_5260450248430230727);
void car_h_26(double *state, double *unused, double *out_5481784053924987936);
void car_H_26(double *state, double *unused, double *out_8872614620161046881);
void car_h_27(double *state, double *unused, double *out_9052316429246035441);
void car_H_27(double *state, double *unused, double *out_7435213560230655638);
void car_h_29(double *state, double *unused, double *out_3868370207912493062);
void car_H_29(double *state, double *unused, double *out_9148576287100206671);
void car_h_28(double *state, double *unused, double *out_2805865371785861973);
void car_H_28(double *state, double *unused, double *out_4215768769539814371);
void car_h_31(double *state, double *unused, double *out_1892367057101840517);
void car_H_31(double *state, double *unused, double *out_5100465339410030229);
void car_predict(double *in_x, double *in_P, double *in_Q, double dt);
void car_set_rotational_inertia(double x);
void car_set_center_to_front(double x);
void car_set_center_to_rear(double x);
void car_set_stiffness_front(double x);
void car_set_stiffness_rear(double x);
}